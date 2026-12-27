"""Company shares from SEC's frames and each long-term series' size facts, without a source."""
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from iirp.db import session
from iirp.extensions import SizeReader
from iirp.jobs.batches import defaults
from iirp.market import company_size
from iirp.models import (
    CollectionStrategy,
    CompanyShares,
    Issuer,
    IssuerPredecessor,
    Job,
    LongPriceBar,
    LongPriceSeries,
    Security,
    SecXbrlFiling,
    StockSize,
)
from iirp.sec.parse import SecSourceError, validate_sec_url
from sqlalchemy import select, update

from tests.market.test_market_lifecycle import (  # noqa: F401
    clean_market,
    market_database,
)

# 21:00 US Eastern on a trading day (inside the idle window), 40 days after a quarter's end.
IDLE = datetime(2026, 11, 10, 2, tzinfo=timezone.utc)
BUSY = datetime(2026, 11, 9, 17, tzinfo=timezone.utc)
LAST = date(2026, 11, 6)


def frame(*rows):
    return json.dumps({"data": [{"cik": cik, "val": val, "end": end, "accn": f"A-{cik}"}
                                for cik, val, end in rows]}).encode()


def test_frames_read_are_fixed_by_the_day():
    paths = company_size.frame_paths(date(2026, 11, 12))
    assert [path for source, path in paths if source == "cover"] == [
        f"dei/EntityCommonStockSharesOutstanding/shares/CY{q}I.json"
        for q in ("2026Q3", "2026Q2", "2026Q1", "2025Q4", "2025Q3")]
    assert [path.rsplit("/", 1)[1] for source, path in paths if source != "cover"] == [
        "CY2026Q3.json", "CY2026Q2.json", "CY2026Q3.json", "CY2026Q2.json"]
    # From 45 days before a quarter's end its instant frame is read too; nine requests at most.
    later = company_size.frame_paths(date(2026, 11, 16))
    assert later[0] == ("cover", "dei/EntityCommonStockSharesOutstanding/shares/CY2026Q4I.json")
    assert len(later) == len(paths) == 9
    for _, path in later:
        validate_sec_url(company_size.FRAMES + path)
    with pytest.raises(SecSourceError):
        validate_sec_url(company_size.FRAMES + "us-gaap/Revenues/USD/CY2026Q3.json")


def test_a_cover_count_wins_then_the_newest_diluted_then_basic():
    frames = [
        ("cover", company_size.parse_frame(frame((1, 100, "2026-10-20"), (2, 0, "2026-10-20")))),
        ("cover", company_size.parse_frame(frame((1, 90, "2026-07-20")))),
        # Alphabet-like: every class counted apart on the cover page; one average for all.
        ("diluted", company_size.parse_frame(frame((3, 12_368, "2026-09-30"), (1, 5, "2026-09-30")))),
        ("diluted", company_size.parse_frame(frame((3, 12_309, "2026-06-30")))),
        ("basic", company_size.parse_frame(frame((3, 12_256, "2026-09-30"), (4, 70, "2026-09-30")))),
    ]
    chosen = company_size.choose(frames)
    assert {cik: (fact["shares"], fact["source"]) for cik, fact in chosen.items()} == {
        "0000000001": (100, "cover"), "0000000003": (12_368, "diluted"),
        "0000000004": (70, "basic")}
    # A zero count is no count: company 2 has none.
    assert "0000000002" not in chosen


def failing(status):
    def fetch(url):
        request = httpx.Request("GET", url)
        raise httpx.HTTPStatusError("no", request=request, response=httpx.Response(status, request=request))
    return fetch


def test_readers_of_the_sizes_get_them_and_a_failing_one_leaves_them_saved(monkeypatch):
    given = []

    def read(s, sizes, at):
        given.append((sizes, at))
        return "read"

    def fail(s, sizes, at):
        s.add(Issuer(id="0000000009", name="undone"))
        s.flush()
        return 1 / 0

    readers = (SizeReader("kept", read), SizeReader("broken", fail))
    monkeypatch.setattr(company_size, "provided",
                        lambda name: readers if name == "COMPANY_SIZES" else ())
    with session() as s, s.begin():
        stock(s, "BIG", "0000000001", [10] * 20)
        shares(s, "0000000001", 100, LAST - timedelta(days=90))
        result = company_size.persist(s, {"prices": company_size.price_facts(s, IDLE)}, IDLE)
    assert (result["kept"], result["broken"]) == ("read", "failed:ZeroDivisionError")
    [(sizes, at)] = given
    assert at == IDLE and [(row["symbol"], row["market_cap"]) for row in sizes] == [
        ("BIG", Decimal(1000))]
    with session() as s, s.begin():
        assert s.get(StockSize, "BIG").market_cap == Decimal(1000)
        assert s.get(Issuer, "0000000009") is None  # what the failing reader wrote is undone
        # Without values nothing is read, and the result says so.
        assert company_size.persist(s, {}, IDLE)["kept"] is None and len(given) == 1


def test_a_frame_not_built_is_skipped_and_other_errors_fail_the_run():
    asked = []

    def fetch(url):
        asked.append(url)
        if url.endswith("CY2026Q4I.json"):
            return failing(404)(url)
        return frame((1, 100, "2026-10-20"))

    paths = company_size.frame_paths(date(2026, 11, 16))
    result = company_size.fetch({"frames": paths}, fetch)
    assert len(asked) == 9
    assert result["frames"][paths[0][1]] is None
    assert result["shares"]["0000000001"]["shares"] == 100
    with pytest.raises(httpx.HTTPStatusError):
        company_size.fetch({"frames": paths}, failing(503))


def cover(*facts, day="2026-10-28"):
    """An inline XBRL report holding cover-page counts [(class member or None, shown, format)]."""
    contexts, numbers = [], []
    for index, (member, shown, form) in enumerate(facts):
        dimension = (f'<xbrli:segment><xbrldi:explicitMember dimension="us-gaap:'
                     f'StatementClassOfStockAxis">us-gaap:{member}</xbrldi:explicitMember>'
                     f'</xbrli:segment>') if member else ""
        contexts.append(f'<xbrli:context id="c{index}"><xbrli:entity>{dimension}</xbrli:entity>'
                        f'<xbrli:period><xbrli:instant>{day}</xbrli:instant></xbrli:period>'
                        f'</xbrli:context>')
        # Each count is shown twice, as a cover page and its summary may.
        numbers += [f'<ix:nonFraction contextRef="c{index}" name="dei:EntityCommonStockShares'
                    f'Outstanding" format="{form}" scale="0">{shown}</ix:nonFraction>'] * 2
    return f"<html>{''.join(numbers)}<ix:resources>{''.join(contexts)}</ix:resources></html>"


def test_a_company_counted_by_class_sums_its_weighted_classes():
    weights = {"CommonClassAMember": 1500, "CommonClassBMember": 1}
    report = cover(("CommonClassAMember", "480,476", "ixt:num-dot-decimal"),
                   ("CommonClassBMember", "1,403,805,594", "ixt:num-dot-decimal"))
    assert company_size.class_count(report, weights) == (480_476 * 1500 + 1_403_805_594,
                                                         "2026-10-28")
    # A class written in words ("no" shares) counts zero; a comma-decimal count is read.
    assert company_size.class_count(cover(
        ("CommonClassAMember", "5.693.585.848", "ixt:num-comma-decimal"),
        ("CommonClassBMember", "no", "ixt-sec:numwordsen")), weights) == (5_693_585_848 * 1500,
                                                                         "2026-10-28")
    # A class without a weight, a count without a class or one unread leaves no count.
    assert company_size.class_count(cover(("CommonClassCMember", "4", "")), weights) is None
    assert company_size.class_count(cover((None, "4", "")), weights) is None
    assert company_size.class_count(cover(("CommonClassBMember", "n/a", "")), weights) is None
    assert company_size.class_count("<html></html>", weights) is None


def test_a_company_without_a_cover_count_is_read_from_its_newest_report(monkeypatch):
    settings = company_size.config()
    monkeypatch.setattr(company_size, "config", lambda: {**settings, "classes": {
        "0000000007": {"CommonClassAMember": 1, "CommonClassBMember": 10}}})
    submissions = json.dumps({"filings": {"recent": {
        "form": ["8-K", "10-Q", "10-K"], "accessionNumber": ["0-26-3", "0-26-2", "0-26-1"],
        "primaryDocument": ["e.htm", "q.htm", "k.htm"]}}}).encode()
    report = cover(("CommonClassAMember", "100", ""), ("CommonClassBMember", "5", ""))
    asked = []

    def fetch(url):
        asked.append(url)
        if "frames" in url:
            return frame((1, 100, "2026-10-20"))
        return submissions if "submissions" in url else report.encode()

    target = {"frames": company_size.frame_paths(date(2026, 11, 16)),
              "classes": ["0000000007"], "day": "2026-11-16"}
    result = company_size.fetch(target, fetch)
    assert result["shares"]["0000000007"] == {"shares": 150, "as_of": "2026-10-28",
                                              "source": "classes", "accession": "0-26-2"}
    assert asked[-1] == "https://www.sec.gov/Archives/edgar/data/7/0262/q.htm"
    assert result["classes"] == {"0000000007": 150}
    for url in asked:
        validate_sec_url(url)
    # A company with a cover-page count is not read again; a report not built is skipped.
    assert company_size.fetch({**target, "classes": ["0000000001"]}, fetch)["classes"] == {}
    result = company_size.fetch(target, lambda url: frame() if "frames" in url
                                else failing(404)(url))
    assert result["classes"] == {"0000000007": None} and "0000000007" not in result["shares"]
    with pytest.raises(httpx.HTTPStatusError):
        company_size.fetch({"classes": ["0000000007"], "day": "2026-11-16"}, failing(503))


def test_a_company_that_began_to_count_by_class_is_not_left_on_its_last_single_count(monkeypatch):
    settings = company_size.config()
    monkeypatch.setattr(company_size, "config", lambda: {**settings, "classes": {
        "0000000007": {"CommonClassAMember": 1, "CommonClassBMember": 1}}})
    submissions = json.dumps({"filings": {"recent": {
        "form": ["10-Q"], "accessionNumber": ["0-26-2"], "primaryDocument": ["q.htm"]}}}).encode()
    report = cover(("CommonClassAMember", "100", ""), ("CommonClassBMember", "5", "")).encode()

    def fetch(day):
        def answer(url):
            if "frames" in url:
                return frame((7, 90, day))
            return submissions if "submissions" in url else report
        return company_size.fetch({"frames": company_size.frame_paths(date(2026, 11, 16)),
                                   "classes": ["0000000007"], "day": "2026-11-16"}, answer)
    # The report's classes count on 2026-10-28; the frames' last single count is from March.
    assert fetch("2026-03-30")["shares"]["0000000007"]["shares"] == 105
    assert fetch("2026-10-20")["shares"]["0000000007"]["shares"] == 90


def test_a_change_of_the_listed_share_leaves_the_companys_count(monkeypatch):
    settings = company_size.config()
    monkeypatch.setattr(company_size, "config",
                        lambda: {**settings, "listing_changes": {"ADR": ["2026-02-02"]}})
    fact = {"symbol": "ADR", "cik": "0000000001", "close": "174", "close_on": "2026-11-06",
            "dollar_volume": None, "splits": [("2026-02-02", "0.5"), ("2026-06-01", "2")]}
    count = CompanyShares(cik="0000000001", shares=1_000, as_of=date(2025, 12, 31), source="classes")
    assert company_size.stock_size(fact, count, IDLE)["shares"] == 2_000


def test_a_company_under_a_new_cik_keeps_the_count_of_the_one_it_replaced():
    old, new = "0000000001", "0000000002"
    with session() as s, s.begin():
        stock(s, "MOVED", new, [100] * 20)
        s.add(Issuer(id=old, name="Moved"))
        s.flush()
        s.add(IssuerPredecessor(predecessor_id=old, successor_id=new, source="name",
                                effective_date=date(2026, 11, 2), evidence={}))
        shares(s, old, 1_000, date(2026, 10, 1))
        run = {"prices": company_size.price_facts(s, IDLE)}
        company_size.persist(s, run, IDLE)
        size = s.get(StockSize, "MOVED")
        assert (size.cik, size.shares, size.market_cap) == (new, 1_000, 100_000)
        assert company_size.lookup(s, ciks=[new], at=IDLE)[1][new].shares == 1_000
        # Each company asked for by itself; the one replaced is not given unless asked for.
        assert {cik: row.cik for cik, row in company_size.saved_counts(s, [new, "0000000009"]).items()
                } == {new: old}
        assert set(company_size.saved_counts(s, [old, new])) == {old, new}
        assert company_size.saved_counts(s, []) == {}
        # Its own first report takes over.
        shares(s, new, 1_010, date(2026, 11, 5))
        company_size.persist(s, run, IDLE)
        s.refresh(size)
        assert size.shares == 1_010


def test_a_depositary_share_is_valued_at_its_share_of_the_count(monkeypatch):
    settings = company_size.config()
    monkeypatch.setattr(company_size, "config",
                        lambda: {**settings, "listed_shares": {"ADR": 5}})
    with session() as s, s.begin():
        stock(s, "ADR", "0000000001", [100] * 20)
        shares(s, "0000000001", 3_000_000_000, date(2026, 10, 1))
        company_size.persist(s, {"prices": company_size.price_facts(s, IDLE)}, IDLE)
        size = s.get(StockSize, "ADR")
    assert size.shares == 600_000_000 and size.market_cap == Decimal("60000000000.00")
    assert company_size.per_listed_share("OTHER") == 1
    # Without a series, a trade in the depositary shares is valued the same way.
    count = CompanyShares(cik="0000000001", shares=3_000_000_000, as_of=date(2026, 10, 1),
                          source="cover")
    view = company_size.size_view(None, count, "100", "adr")
    assert view["shares"] == 600_000_000 and view["market_cap"] == Decimal("60000000000.00")


def test_the_tables_name_weights_and_ratios():
    settings = company_size.config()
    assert all(value > 0 for value in settings["listed_shares"].values())
    for weights in settings["classes"].values():
        assert weights and all(value >= 0 for value in weights.values())
        assert any(value > 0 for value in weights.values())
    assert all(len(cik) == 10 and cik.isdigit() for cik in settings["classes"])


def test_a_count_in_another_unit_than_the_companys_others_is_not_chosen():
    day, older = "2026-10-20", "2026-07-20"
    frames = [("cover", {"0000000001": (198_077_418_000, day, "A"), "0000000002": (1, day, "B")}),
              ("cover", {"0000000001": (198_077_418, older, "C")}),
              ("diluted", {"0000000001": (189_531_000, "2026-09-30", "A"),
                           "0000000002": (624_000_000, "2026-09-30", "B"), "0000000003": (5, "2026-09-30", "D")}),
              ("basic", {"0000000002": (620_000_000, "2026-09-30", "B")})]
    chosen = company_size.choose(frames)
    assert {cik: (fact["shares"], fact["source"]) for cik, fact in chosen.items()} == {
        "0000000001": (198_077_418, "cover"), "0000000002": (624_000_000, "diluted"),
        "0000000003": (5, "diluted")}


@pytest.mark.parametrize(("ratio", "shares"), [
    ("6.665", 1_000_000), ("1.241", 1_000_000),  # spin-offs: the price fell, the count did not
    ("2", 2_000_000), ("1.5", 1_500_000), ("0.2", 200_000), ("0.066666666667", 66_667),
    ("0.9535", 953_500)])  # a consolidation beside a spin-off
def test_a_spin_off_saved_as_a_split_leaves_the_share_count(ratio, shares):
    fact = {"symbol": "PARENT", "cik": "0000000001", "close": "6", "close_on": "2026-10-02",
            "dollar_volume": None, "splits": [("2026-10-01", ratio)]}
    count = CompanyShares(cik="0000000001", shares=1_000_000, as_of=date(2026, 7, 30), source="cover")
    size = company_size.stock_size(fact, count, IDLE)
    assert (size["shares"], size["market_cap"]) == (shares, shares * 6)


def test_an_average_filed_after_a_split_is_in_the_new_shares_already():
    """Mastercard split 10-for-1 on 2014-01-22; its report for 2013, filed 2014-02-14, states the
    December quarter's average as 1,205 million shares, after 121 million the quarter before."""
    split, quarter = ("2026-10-12", "10"), date(2026, 9, 30)
    fact = {"symbol": "MA", "cik": "0000000001", "close": "80", "close_on": "2026-11-06",
            "dollar_volume": None, "splits": [split]}
    def shares(source, count, filed):
        row = CompanyShares(cik="0000000001", shares=count, as_of=quarter, source=source)
        return company_size.stock_size(fact, row, IDLE, filed)["shares"]
    assert shares("diluted", 1_205_000_000, date(2026, 10, 30)) == 1_205_000_000
    # Filed before the split, or a cover-page count (of its own day): the split comes after it.
    assert shares("diluted", 121_000_000, date(2026, 10, 9)) == 1_210_000_000
    assert shares("cover", 121_000_000, date(2026, 10, 30)) == 1_210_000_000
    assert shares("diluted", 121_000_000, None) == 1_210_000_000


def stock(s, symbol, cik, closes, *, volume=1_000_000, splits=()):
    """A long-term series whose bars end on LAST, one per weekday, closes oldest first."""
    if cik:
        s.merge(Issuer(id=cik, name=symbol))
    security = Security(symbol=symbol, name=symbol, instrument="EQUITY", issuer_id=cik,
                        status="VERIFIED", calendar="XNYS")
    s.add(security)
    s.flush()
    days, day = [], LAST
    while len(days) < len(closes):
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    days.reverse()
    series = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=days[0],
                             start_date=days[0], end_date=LAST, complete_through=LAST,
                             fetched_at=IDLE - timedelta(hours=3))
    s.add(series)
    s.flush()
    split_days = dict(splits)
    for day, close in zip(days, closes):
        s.add(LongPriceBar(cache_id=series.id, session_date=day, open=close, high=close, low=close,
                           close=close, volume=volume, dividends=0,
                           splits=split_days.get(day, 0), status="VALID"))
    s.flush()
    return series


def shares(s, cik, count, as_of, source="cover"):
    s.add(CompanyShares(cik=cik, shares=count, as_of=as_of, source=source, accession="A",
                        updated_at=IDLE))


def test_market_value_and_dollar_volume_by_hand():
    with session() as s, s.begin():
        # 20 sessions at 10..29: average close 19.5, one million shares a day.
        stock(s, "BIG", "0000000001", list(range(10, 30)))
        # A 2-for-1 split after the count's date doubles the count.
        stock(s, "SPLT", "0000000002", [50] * 25, splits=[(LAST - timedelta(days=2), 2)])
        # Too few sessions for the average; no count saved: no market value.
        stock(s, "NEW", "0000000003", [7] * 5)
        shares(s, "0000000001", 1_000_000_000, date(2026, 10, 20))
        shares(s, "0000000002", 300, date(2026, 9, 30), "diluted")
        facts = company_size.price_facts(s, IDLE)
        result = company_size.persist(s, {"shares": {}, "prices": facts}, IDLE)
        sizes = {row.symbol: row for row in s.scalars(select(StockSize))}
    assert result["series"] == 3 and result["with_market_cap"] == 2
    big = sizes["BIG"]
    assert big.close == 29 and big.close_on == LAST
    assert big.dollar_volume == Decimal("19500000.00")
    assert big.market_cap == Decimal("29000000000.00")
    assert (sizes["SPLT"].shares, sizes["SPLT"].shares_source) == (600, "diluted")
    assert sizes["SPLT"].market_cap == Decimal("30000.00")
    assert sizes["NEW"].dollar_volume is None and sizes["NEW"].market_cap is None
    # The average's report was filed after the split: its count is in the new shares already.
    with session() as s, s.begin():
        s.add(SecXbrlFiling(cik="0000000002", accession="A", form="10-Q", filed=LAST))
        s.flush()
        company_size.persist(s, {"shares": {}, "prices": facts}, IDLE)
        s.expire_all()
        assert s.get(StockSize, "SPLT").shares == 300


def test_an_old_count_is_not_used():
    with session() as s, s.begin():
        stock(s, "OLD", "0000000001", [10] * 20)
        shares(s, "0000000001", 1000, IDLE.date() - timedelta(days=551))
        company_size.persist(s, {"prices": company_size.price_facts(s, IDLE)}, IDLE)
        assert s.get(StockSize, "OLD").market_cap is None
        stocks, counts = company_size.lookup(s, symbols=["OLD"], ciks=["0000000001"], at=IDLE)
    assert counts == {}
    view = company_size.size_view(None, None, Decimal("12"))
    assert view["market_cap"] is None and view["basis"] == "trade_price"


def test_a_company_without_a_series_is_valued_at_a_trade_price():
    with session() as s, s.begin():
        shares(s, "0000000009", 2_000_000, date(2026, 10, 1))
        stocks, counts = company_size.lookup(s, symbols=["NONE"], ciks=["0000000009"], at=IDLE)
        view = company_size.size_view(stocks.get("NONE"), counts.get("0000000009"), "4.5")
    assert view["market_cap"] == Decimal("9000000.00") and view["basis"] == "trade_price"
    assert view["dollar_volume"] is None


def test_saving_again_writes_nothing():
    response = {"shares": {"0000000001": {"shares": 100, "as_of": "2026-10-20", "source": "cover",
                                          "accession": "A"}}}
    with session() as s, s.begin():
        stock(s, "BIG", "0000000001", [10] * 20)
        response["prices"] = company_size.price_facts(s, IDLE)
        first = company_size.persist(s, response, IDLE)
        again = company_size.persist(s, response, IDLE + timedelta(days=1))
    assert (first["shares_written"], first["series_written"]) == (1, 1)
    assert (again["shares_written"], again["series_written"]) == (0, 0)


def runs(s):
    return list(s.scalars(select(Job).where(Job.kind == company_size.KIND)))


@pytest.fixture
def sec_on(monkeypatch):
    import iirp.jobs.providers as providers
    monkeypatch.setattr(providers, "sec_configured", lambda: True)
    monkeypatch.setattr(company_size, "_asked", [float("-inf")])


def test_a_run_is_enqueued_only_in_the_idle_window_and_once(sec_on, monkeypatch):
    with session() as s, s.begin():
        defaults(s)
        stock(s, "BIG", "0000000001", [10] * 20)
        assert company_size.schedule(s, BUSY) is None
        job = company_size.schedule(s, IDLE)
        assert job.target["fetch"] is True and len(job.target["frames"]) == 9
        assert job.target["classes"] == sorted(company_size.config()["classes"])
        monkeypatch.setattr(company_size, "_asked", [float("-inf")])
        # One active run at a time.
        assert company_size.schedule(s, IDLE) is None
        assert len(runs(s)) == 1


def finished(s, at, *, fetch=True):
    s.add(Job(kind=company_size.KIND, title="", target={"fetch": fetch}, idempotency_key=str(at),
              trigger="automatic", status="SUCCEEDED", created_at=at - timedelta(minutes=5),
              finished_at=at))


def test_frames_are_read_daily_in_season_weekly_otherwise_and_prices_after_new_bars(sec_on):
    with session() as s, s.begin():
        defaults(s)
        stock(s, "BIG", "0000000001", [10] * 20)
        # The last run read frames 22 hours ago and began after the series' last fetch.
        finished(s, IDLE - timedelta(hours=2), fetch=False)
        finished(s, IDLE - timedelta(hours=22))
        # In season a day later: frames again; prices only after newer bars.
        assert company_size.due(s, IDLE) == (False, False)
        assert company_size.due(s, IDLE + timedelta(hours=1)) == (True, True)
        s.execute(update(LongPriceSeries).values(fetched_at=IDLE - timedelta(minutes=90)))
        assert company_size.due(s, IDLE) == (False, True)
        # At most every recompute_minutes after the last run ended.
        assert company_size.due(s, IDLE - timedelta(minutes=80)) == (False, False)
        # Out of season (75 days after the quarter's end): weekly.
        december = datetime(2026, 12, 15, 2, tzinfo=timezone.utc)
        s.execute(update(Job).values(finished_at=december - timedelta(days=3)))
        assert company_size.due(s, december)[0] is False
        assert company_size.due(s, december + timedelta(days=4))[0] is True
        # SEC collection switched off: no frames.
        s.execute(update(CollectionStrategy).where(CollectionStrategy.key == "sec")
                  .values(enabled=False))
        assert company_size.due(s, december + timedelta(days=4))[0] is False


def test_the_last_run_is_the_newest_of_either_finished_status_read_newest_first():
    from iirp.db import engine
    from sqlalchemy import event

    with session() as s, s.begin():
        finished(s, IDLE - timedelta(hours=30))
        finished(s, IDLE - timedelta(hours=5), fetch=False)
        s.add(Job(kind=company_size.KIND, title="", target={"fetch": True}, idempotency_key="p",
                  trigger="automatic", status="PARTIAL", finished_at=IDLE - timedelta(hours=10),
                  created_at=IDLE - timedelta(hours=11)))
        s.add(Job(kind=company_size.KIND, title="", target={"fetch": True}, idempotency_key="f",
                  trigger="automatic", status="FAILED", finished_at=IDLE - timedelta(hours=1),
                  created_at=IDLE - timedelta(hours=2)))
        s.flush()
        statements = []
        listen = lambda *args: statements.append(args[2])  # noqa: E731
        event.listen(engine(), "before_cursor_execute", listen)
        try:
            assert company_size._last_run(s, frames=True) == (
                IDLE - timedelta(hours=11), IDLE - timedelta(hours=10))
            assert company_size._last_run(s, frames=False)[1] == IDLE - timedelta(hours=5)
        finally:
            event.remove(engine(), "before_cursor_execute", listen)
        # Each status stops at its newest match instead of sorting every finished run.
        assert all(sql.count("LIMIT") == 3 and "UNION ALL" in sql for sql in statements)
        s.execute(update(Job).where(Job.status != "FAILED").values(status="CANCELLED"))
        assert company_size._last_run(s, frames=True) == (None, None)


def test_a_stopped_series_is_not_computed_and_an_old_close_not_read():
    with session() as s, s.begin():
        stock(s, "LIVE", "0000000001", [10] * 20)
        stopped = stock(s, "GONE", "0000000002", [10] * 20)
        company_size.persist(s, {"prices": company_size.price_facts(s, IDLE)}, IDLE)
        stopped.active = False
        assert [fact["symbol"] for fact in company_size.price_facts(s, IDLE)] == ["LIVE"]
        later = IDLE + timedelta(days=15)
        stocks, _ = company_size.lookup(s, symbols=["LIVE", "GONE"], at=IDLE)
        assert sorted(stocks) == ["GONE", "LIVE"]
        assert company_size.lookup(s, symbols=["LIVE"], at=later)[0] == {}


def report(*facts, day="2026-10-28", cik="0000000001"):
    """An inline XBRL report holding cover-page counts [(dimension or None, shown, CIK or None)],
    a dimension being (axis, member); a context names ``cik`` unless its fact names another."""
    contexts, numbers = [], []
    for index, (dimension, shown, entity) in enumerate(facts):
        segment = (f'<xbrli:segment><xbrldi:explicitMember dimension="x:{dimension[0]}">'
                   f'x:{dimension[1]}</xbrldi:explicitMember></xbrli:segment>') if dimension else ""
        contexts.append(f'<xbrli:context id="c{index}"><xbrli:entity><xbrli:identifier scheme='
                        f'"http://www.sec.gov/CIK">{entity or cik}</xbrli:identifier>{segment}'
                        f'</xbrli:entity><xbrli:period><xbrli:instant>{day}</xbrli:instant>'
                        f'</xbrli:period></xbrli:context>')
        numbers.append(f'<ix:nonFraction contextRef="c{index}" name="dei:EntityCommonStockShares'
                       f'Outstanding" scale="0">{shown}</ix:nonFraction>')
    return f"<html>{''.join(numbers)}<ix:resources>{''.join(contexts)}</ix:resources></html>"


def test_a_company_s_own_count_is_read_from_a_combined_report():
    entity = ("LegalEntityAxis", "AEPTexasInc.Member")
    # A utility's report: the parent's count without a dimension, its co-registrants' with one.
    combined = report((None, "544,526,330", None), (entity, "100", None),
                      (("LegalEntityAxis", "OhioPowerMember"), "27,952,473", None))
    assert company_size.own_count(combined, "0000000001") == (544_526_330, "2026-10-28")
    # A context naming another company is not counted; nor is a count of its own.
    assert company_size.own_count(report((None, "7", "0000000002")), "0000000001") is None
    # One class with shares is the company's count; a class with none is left out.
    one = report((("StatementClassOfStockAxis", "CommonStockMember"), "550,380,112", None),
                 (("StatementClassOfStockAxis", "NonvotingCommonStockMember"), "0", None))
    assert company_size.own_count(one, "1") == (550_380_112, "2026-10-28")
    # Two classes with shares, or two different counts without a dimension, are no count.
    two = report((("StatementClassOfStockAxis", "CommonClassAMember"), "274,521,161", None),
                 (("StatementClassOfStockAxis", "CommonClassBMember"), "70,009,005", None))
    assert company_size.own_count(two, "0000000001") is None
    assert company_size.own_count(report((None, "5", None), (None, "6", None)), "1") is None
    assert company_size.own_count("<html></html>", "0000000001") is None


def test_a_lagging_count_is_read_from_the_newest_report():
    submissions = json.dumps({"filings": {"recent": {
        "form": ["8-K", "10-Q"], "accessionNumber": ["0-26-9", "0-26-8"],
        "primaryDocument": ["e.htm", "q.htm"]}}}).encode()
    asked = []

    def fetch(url):
        asked.append(url)
        if "frames" in url:
            # Company 1's newest frames count is from May; company 2's is current.
            return frame((1, 90, "2026-05-05"), (2, 50, "2026-10-20"))
        return submissions if "submissions" in url else report((None, "95", None)).encode()

    prices = [{"cik": "0000000001", "symbol": "LAG"}, {"cik": "0000000002", "symbol": "NOW"},
              {"cik": None, "symbol": "ETF"}]
    target = {"frames": company_size.frame_paths(date(2026, 11, 16)), "prices": prices,
              "day": "2026-11-16"}
    result = company_size.fetch(target, fetch)
    assert result["shares"]["0000000001"] == {"shares": 95, "as_of": "2026-10-28",
                                              "source": "report", "accession": "0-26-8"}
    assert result["shares"]["0000000002"]["source"] == "cover"
    assert result["reports"] == {"0000000001": "2026-10-28"}
    # The frames' count the report's replaces is handed on for guests.
    assert result["replaced"]["0000000001"]["shares"] == 90
    assert result["replaced"]["0000000001"]["as_of"] == "2026-05-05"
    assert asked[-2:] == ["https://data.sec.gov/submissions/CIK0000000001.json",
                          "https://www.sec.gov/Archives/edgar/data/1/0268/q.htm"]
    for url in asked:
        validate_sec_url(url)
    # A report read before is not read again; its count is kept.
    saved = result["shares"]["0000000001"]
    asked.clear()
    again = company_size.fetch({**target, "saved": {"0000000001": saved}}, fetch)
    assert again["shares"]["0000000001"] == saved and not asked[-1].endswith("q.htm")
    assert again["replaced"]["0000000001"]["shares"] == 90
    # The newest report is the one counted, or its count is not newer: the frames count stays.
    current = json.dumps({"filings": {"recent": {"form": ["10-Q"], "accessionNumber": ["A-1"],
                                                 "primaryDocument": ["q.htm"]}}}).encode()
    kept = company_size.fetch(target, lambda url: current if "submissions" in url else fetch(url))
    assert kept["shares"]["0000000001"]["shares"] == 90 and kept["reports"] == {
        "0000000001": None}
    older = company_size.fetch(target, lambda url: report((None, "95", None), day="2026-04-30")
                               .encode() if url.endswith("q.htm") else fetch(url))
    assert older["shares"]["0000000001"]["source"] == "cover"
    # A list SEC has not built is skipped; a run that reads no frames reads no report.
    missing = company_size.fetch(target, lambda url: failing(404)(url) if "submissions" in url
                                 else fetch(url))
    assert missing["reports"] == {"0000000001": None}
    assert company_size.fetch({**target, "frames": []}, fetch)["reports"] == {}
    # An old weighted average lags too; a current one does not.
    averages = {"0000000001": {"source": "diluted", "as_of": "2026-07-26"},
                "0000000002": {"source": "diluted", "as_of": "2026-09-30"}}
    assert company_size.lagging(averages, target) == ["0000000001"]


def test_a_run_stops_looking_companies_up_in_time_and_keeps_the_rest_s_saved_counts(monkeypatch):
    ciks = [f"{number:010d}" for number in range(1, 201)]
    clock = [1000.0]
    monkeypatch.setattr(company_size.time, "monotonic", lambda: clock[0])
    asked = []

    def fetch(url):
        # SEC is asked twice a second at most.
        clock[0] += 0.5
        if "frames" in url:
            # Every count but the last company's is from September: none is current in January.
            return frame(*((int(cik), 90, "2026-09-25") for cik in ciks[:-1]))
        asked.append(url)
        return json.dumps({"filings": {"recent": {
            "form": ["10-Q"], "accessionNumber": ["A-1"], "primaryDocument": ["q.htm"]}}}).encode()

    frames_on = date(2027, 1, 9)
    saved = {"shares": 95, "as_of": "2026-10-28", "source": "report", "accession": "0-26-8"}
    old = {**saved, "as_of": "2026-05-28"}
    target = {"frames": company_size.frame_paths(frames_on), "day": str(frames_on),
              "prices": [{"cik": cik, "symbol": cik} for cik in ciks],
              "saved": {cik: old if cik == ciks[0] else saved for cik in ciks}}
    began = clock[0]
    result = company_size.fetch(target, fetch)
    limit = company_size.config()["shares"]["report_seconds"]
    # Without the limit 200 companies take longer than a source unit may (110 seconds).
    assert clock[0] - began <= limit + 1 < 110
    assert 0 < len(asked) < 200 and len(result["reports"]) + result["reports_left"] == 200
    assert result["prices"] == target["prices"]
    # A company without any count comes first; one not reached keeps the newest count saved.
    assert asked[0].endswith(f"CIK{ciks[-1]}.json")
    left = [cik for cik in ciks if cik not in result["reports"]]
    assert len(left) == result["reports_left"]
    for cik in left:
        found = result["shares"][cik]
        assert found["shares"] == (90 if cik == ciks[0] else 95)
        assert cik == ciks[0] or result["replaced"][cik]["shares"] == 90
    # Another day's run takes them in another order, the same day's in the same.
    rest = ciks[:-1]
    chosen = dict.fromkeys(rest)
    assert company_size.in_turn(rest, chosen, "2027-01-09") == company_size.in_turn(
        rest, chosen, "2027-01-09") != company_size.in_turn(rest, chosen, "2027-01-10")


def test_after_a_failed_read_the_values_are_computed_and_the_source_asked_later(sec_on):
    with session() as s, s.begin():
        defaults(s)
        stock(s, "BIG", "0000000001", [10] * 20)
        finished(s, IDLE - timedelta(hours=30))
        s.execute(update(LongPriceSeries).values(fetched_at=IDLE - timedelta(hours=1)))
        assert company_size.due(s, IDLE) == (True, True)
        s.add(Job(kind=company_size.KIND, title="", target={"fetch": True}, idempotency_key="f",
                  trigger="automatic", status="FAILED", finished_at=IDLE,
                  created_at=IDLE - timedelta(minutes=2)))
        assert company_size.due(s, IDLE + timedelta(minutes=1)) == (False, True)
        # The values are computed once; the frames are due again an hour after the failure.
        finished(s, IDLE + timedelta(minutes=3), fetch=False)
        assert company_size.due(s, IDLE + timedelta(minutes=30)) == (False, False)
        assert company_size.due(s, IDLE + timedelta(minutes=60)) == (True, True)


def test_a_count_read_from_a_report_is_saved_and_handed_to_the_next_run():
    fact = {"shares": 95, "as_of": "2026-10-28", "source": "report", "accession": "0-26-8"}
    with session() as s, s.begin():
        stock(s, "LAG", "0000000001", [10] * 20)
        stock(s, "NOW", "0000000002", [10] * 20)
        shares(s, "0000000002", 50, date(2026, 10, 20))
        prices = company_size.price_facts(s, IDLE)
        company_size.persist(s, {"shares": {"0000000001": fact}, "prices": prices}, IDLE)
        assert s.get(StockSize, "LAG").shares_source == "report"
        prepared = company_size.prepared(s, IDLE)
    assert prepared["saved"] == {"0000000001": fact}
    assert prepared["prices"] == prices


def test_a_count_read_from_a_report_keeps_the_frames_count_it_replaced():
    read = {"shares": 95, "as_of": "2026-10-28", "source": "report", "accession": "0-26-8"}
    frames = {"shares": 90, "as_of": "2026-05-05", "source": "cover", "accession": "0-26-1"}

    def kept(s, cik):
        row = s.get(CompanyShares, cik)
        return (row.source, row.frames_shares, row.frames_as_of, row.frames_source,
                row.frames_accession)

    with session() as s, s.begin():
        stock(s, "LAG", "0000000001", [10] * 20)
        stock(s, "OLD", "0000000002", [10] * 20)
        shares(s, "0000000002", 40, date(2026, 4, 30))
        prices = company_size.price_facts(s, IDLE)
        # Company 1's frames gave a count this run; company 2's none, so its saved one is kept.
        company_size.persist(s, {"shares": {"0000000001": read, "0000000002": read},
                                 "replaced": {"0000000001": frames, "0000000002": None},
                                 "prices": prices}, IDLE)
        s.expire_all()
        assert kept(s, "0000000001") == ("report", 90, date(2026, 5, 5), "cover", "0-26-1")
        assert kept(s, "0000000002") == ("report", 40, date(2026, 4, 30), "cover", "A")
        # A later run that reuses the report without a frames count keeps the one saved.
        company_size.persist(s, {"shares": {"0000000001": read}, "replaced": {"0000000001": None},
                                 "prices": prices}, IDLE)
        s.expire_all()
        assert kept(s, "0000000001") == ("report", 90, date(2026, 5, 5), "cover", "0-26-1")
        # A count from the frames clears them.
        company_size.persist(s, {"shares": {"0000000001": frames}, "prices": prices}, IDLE)
        s.expire_all()
        assert kept(s, "0000000001") == ("cover", None, None, None, None)


def test_the_run_lists_what_the_tables_lack(monkeypatch):
    settings = company_size.config()
    monkeypatch.setattr(company_size, "config", lambda: {**settings, "classes": {},
                                                         "listed_shares": {"ONE": 1}})
    forms = {"1": "20-F", "2": "40-F/A", "3": "10-K"}
    # Company 3's report counts two classes with shares.
    classes = report((("StatementClassOfStockAxis", "CommonClassAMember"), "5", None),
                     (("StatementClassOfStockAxis", "CommonClassBMember"), "6", None),
                     cik="0000000003")

    def fetch(url):
        if "Diluted" in url:
            return frame((4, 70, "2026-09-30"))
        if "frames" in url:
            return frame() if "Basic" in url else frame((1, 9, "2025-12-31"), (2, 8, "2025-12-31"))
        if "submissions" in url:
            return json.dumps({"filings": {"recent": {
                "form": [forms[url[-6]]], "accessionNumber": ["0-26-8"],
                "primaryDocument": ["r.htm"]}}}).encode()
        return classes.encode()

    prices = [{"cik": f"000000000{n}", "symbol": symbol}
              for n, symbol in enumerate(("ONE", "TWO", "THR", "FOU"), 1)]
    target = {"frames": company_size.frame_paths(date(2026, 11, 16)), "prices": prices,
              "day": "2026-11-16"}
    result = company_size.fetch(target, fetch)
    # Foreign issuers' annual reports without a ratio (ONE is named), several classes without
    # weights, and a company counted from its weighted average.
    assert result["unregistered"] == {
        "depositary": {"0000000002": "40-F/A"},
        "classes": {"0000000003": ["CommonClassAMember", "CommonClassBMember"]},
        "averaged": ["0000000004"]}
    assert company_size.fetch({**target, "frames": []}, fetch)["unregistered"] == {}
