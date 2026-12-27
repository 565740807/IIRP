"""Small, synthetic browser fixtures; never reads or writes an installation database."""

import hashlib
import json
import runpy
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from iirp.analysis.calendar import (
    ET,
    last_completed_session,
    previous_session,
    session_bounds,
    sessions,
)
from iirp.analysis.event_windows import analyze_events
from iirp.analysis.research import compute_research
from iirp.config import ROOT, settings
from iirp.db import engine, session
from iirp.insider.common import FILING_DATE_ONLY
from iirp.insider.facts import persist_document
from iirp.insider.records import resolve_amendment
from iirp.jobs.batches import defaults
from iirp.jobs.queue import ensure_defaults
from iirp.market.instruments import INSTRUMENTS
from iirp.market.stock_quotes import stock_quote, stock_session
from iirp.market.yahoo import quote_from_history
from iirp.models import (
    AmendmentRelation,
    AnalysisRequest,
    AnalysisResult,
    Base,
    Batch,
    CollectionStrategy,
    CompanyShares,
    EarningsSource,
    EventSet,
    Filing,
    FilingVersion,
    IndexConstituent,
    IndexConstituentState,
    IndexMembership,
    Issuer,
    IssuerPredecessor,
    Job,
    LongPriceBar,
    LongPriceSeries,
    MarketQuote,
    RequestScope,
    Security,
    SourceObject,
    TransactionEvent,
    WatchlistItem,
    now,
)
from sqlalchemy import select, text
from sqlalchemy.engine import make_url


def require_test_database():
    import re

    url = make_url(settings().database_url)
    if (not re.fullmatch(r"iirp_v1_test_[a-z0-9_]{1,40}", url.database or "")
            or not re.fullmatch(r"(?:127\.0\.0\.1|localhost|iirp-e2e-[a-f0-9]{12}(?:-[a-z]+)*-pg)", url.host or "")):
        raise SystemExit("Browser fixtures require an iirp_v1_test_* database")


def filing_date_only(s, xml_template, source_dir, cutoff, *, days=400, ticker="HIST", cik=130,
                     owners=(901, 902)):
    """An older filing of its own issuer and owners known only by its filing date: its facts
    carry that date's 22:00 Eastern bound and say so, and form no feed group."""
    filed = cutoff - timedelta(days=days)
    content = (xml_template.replace("2026-08-31", str(filed - timedelta(days=2)))
               .replace("DEMO", ticker).replace("<issuerCik>123", f"<issuerCik>{cik}")
               .replace("<rptOwnerCik>456", f"<rptOwnerCik>{owners[0]}")
               .replace("<rptOwnerCik>789", f"<rptOwnerCik>{owners[1]}"))
    digest = hashlib.sha256(content.encode()).hexdigest()
    (source_dir / digest).write_text(content)
    s.add(SourceObject(sha256=digest, relative_path="synthetic/" + digest,
                       byte_size=len(content), media_type="application/xml"))
    s.flush()
    accession = f"{cik:010d}-25-000001"
    path = f"{cik}/{accession.replace('-', '')}/ownership.xml"
    url = f"https://www.sec.gov/Archives/edgar/data/{path}"
    persist_document(s, SimpleNamespace(id=None, target={}), {"filing": {
        "accession": accession, "form": "4", "accepted_at": None, "filing_date": str(filed),
        "document_url": url, "xml_payload": content, "xml_encoding": "utf8", "xml_sha256": digest,
    }}, {url: digest})
    bound = datetime.combine(filed, time(22), tzinfo=ET)
    filing = s.get(Filing, accession)
    filing.accepted_at = bound
    version = s.get(FilingVersion, filing.current_version)
    metadata = {**version.data.get("source_metadata", {}), "accepted_at": bound.isoformat(),
                "accepted_at_basis": FILING_DATE_ONLY}
    version.data = {**version.data, "source_metadata": metadata}
    events = s.scalars(select(TransactionEvent).where(TransactionEvent.accession == accession))
    for event in events:
        event.accepted_at = bound
        event.data = {**event.data, "accepted_at_basis": FILING_DATE_ONLY}
    s.flush()
    return s.scalar(select(TransactionEvent.id).where(
        TransactionEvent.accession == accession, TransactionEvent.transaction_code == "P"))


def company_sizes(s, cutoff, stamp):
    """Share counts and size facts: DEMO large (one count for its classes, ``diluted``), SAMP mid,
    SMLC small and MICR micro at their trade price, TEST without a count. Every saved series
    trades about $2.5 million a day."""
    from iirp.market import company_size

    for cik, count, source in ((123, 2_000_000_000, "diluted"), (124, 100_000_000, "cover"),
                               (181, 40_000_000, "cover"), (182, 4_000_000, "cover")):
        s.add(CompanyShares(cik=f"{cik:010d}", shares=count, as_of=cutoff - timedelta(days=20),
                            source=source, accession=None, updated_at=stamp))
    s.flush()
    company_size.persist(s, {"prices": company_size.price_facts(s, stamp)}, stamp)


def dividend_gaps(s, days):
    """Quarterly Yahoo dividends with one gap each, and an AI answer that fills them.

    DIVA skips two payments and resumes at the same amount (likely missing), with a 2:1
    split after the gap: Yahoo's amounts are split-adjusted, the answer's are per share at
    the time. DIVB skips three and resumes lower (maybe paused). The answer has two new
    rows (one uncertain), one row the same as Yahoo's, one conflict, one rejected code and
    a no-dividend range covering DIVB's gap. Bars are kept between clocks, so the
    dividends and splits are written again each time.
    """
    def day(k, shift=0):
        return days[len(days) - 11 - 63 * k + shift]

    series = {item.symbol: item for item in s.scalars(
        select(LongPriceSeries).where(LongPriceSeries.symbol.in_(["DIVA", "DIVB"])))}
    s.execute(LongPriceBar.__table__.update()
              .where(LongPriceBar.cache_id.in_([item.id for item in series.values()]))
              .values(dividends=None, splits=None))
    paid = {"DIVA": {day(k): "0.25" for k in range(13) if k not in (5, 6)},
            "DIVB": {day(k): "0.30" if k > 4 else "0.20" for k in range(13) if k not in (5, 6, 7)}}
    for symbol, payments in paid.items():
        for when, amount in payments.items():
            s.execute(LongPriceBar.__table__.update().where(
                LongPriceBar.cache_id == series[symbol].id, LongPriceBar.session_date == when)
                .values(dividends=amount))
    s.execute(LongPriceBar.__table__.update().where(
        LongPriceBar.cache_id == series["DIVA"].id, LongPriceBar.session_date == day(2, -30))
        .values(splits="2"))
    source = {"currency": "USD", "kind": "regular", "source": "SYNTHETIC IR"}
    answer = {"dividends": [
        {"ticker": "DIVA", "ex_date": str(day(6)), "amount": 0.5, **source,
         "url": "https://example.com/diva-1"},
        {"ticker": "DIVA", "ex_date": str(day(5)), "amount": 0.5, **source,
         "url": "https://example.com/diva-2", "uncertain": True, "note": "SYNTHETIC record date"},
        {"ticker": "DIVA", "ex_date": str(day(7)), "amount": 0.5, **source,
         "url": "https://example.com/diva-3"},
        {"ticker": "DIVB", "ex_date": str(day(8)), "amount": 0.35, **source,
         "url": "https://example.com/divb-1"},
        {"ticker": "NOPE", "ex_date": str(day(6)), "amount": 0.5, **source,
         "url": "https://example.com/nope"},
    ], "none": [{"ticker": "DIVB", "from": str(day(8) + timedelta(days=1)),
                 "to": str(day(4) - timedelta(days=1)), "source": "SYNTHETIC IR",
                 "url": "https://example.com/divb-none"}]}
    return {"supplement_answer": json.dumps(answer, indent=1)}


# SPLT split 8-for-1 and RVRS 1-for-10 ten sessions ago. Each bought before, filed in the
# shares of its trade day (SPLT 12,500 at $202.00, RVRS 1,000,000 at $2.525): 100,000 at $25.25
# in today's shares, beside the flat synthetic bars.
SPLITS = (("SPLT", 191, (913, 914), "202.00", "12500", "8"),
          ("RVRS", 192, (915, 916), "2.525", "1000000", "0.1"))


def split_filings(s, xml_template, source_dir, cutoff):
    """The SPLITS purchases, older than the Insider overview's periods (no feed group)."""
    ids = {}
    for ticker, cik, owners, price, shares, _ in SPLITS:
        filed = (xml_template.replace("25.25", price)
                 .replace("<value>100000</value>", f"<value>{shares}</value>")
                 .replace("<value>200000</value>", f"<value>{int(shares) * 2}</value>"))
        ids[f"split_{ticker.lower()}"] = filing_date_only(
            s, filed, source_dir, cutoff, days=120, ticker=ticker, cik=cik, owners=owners)
    return ids


def split_bars(s, days):
    """The SPLITS on their bars; bars are kept between clocks, so they are written each time."""
    for ticker, *_, ratio in SPLITS:
        series = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == ticker))
        s.execute(LongPriceBar.__table__.update().where(LongPriceBar.cache_id == series.id)
                  .values(splits=None))
        s.execute(LongPriceBar.__table__.update().where(
            LongPriceBar.cache_id == series.id, LongPriceBar.session_date == days[-11])
            .values(splits=ratio))


# Past members BLK000-BLK359, alternating between the indexes, each joined from 2016-01-04
# (every 4 days) and removed a year later: 720 more changes, enough for many prompt batches.
BULK_MEMBERS = 360


def index_changes(s, cutoff):
    """Index membership with five named changes, 720 bulk ones and two AI answers.

    DEMO joined the S&P 500 on a saved weekly list three weeks ago (an observed date);
    IDXB joined and IDXC left it on 2024-03-18, IDXD joined and IDXE left the Nasdaq-100
    on 2023-12-18 (effective dates from the dataset). The first answer saves IDXD and IDXE;
    the second then previews two new rows (one uncertain), the same IDXD day, another IDXE
    day (a conflict) and a ticker that never changed (rejected). The bulk past members
    (``BULK_MEMBERS``) change only in 2016-2020.
    """
    for index in ("sp500", "nasdaq100"):
        s.add(IndexConstituentState(index_name=index, membership_from=date(2016, 1, 1)))
    seen = cutoff - timedelta(days=21)
    for index, ticker, source, joined, removed in (
            ("sp500", "DEMO", "observed", seen, None),
            ("sp500", "IDXB", "imported", date(2024, 3, 18), None),
            ("sp500", "IDXC", "imported", date(2015, 1, 2), date(2024, 3, 18)),
            ("nasdaq100", "IDXD", "imported", date(2023, 12, 18), None),
            ("nasdaq100", "IDXE", "imported", date(2010, 1, 4), date(2023, 12, 18))):
        s.add(IndexMembership(index_name=index, ticker=ticker, joined_on=joined, removed_on=removed,
                              source=source))
    for n in range(BULK_MEMBERS):
        joined = date(2016, 1, 4) + timedelta(days=4 * n)
        s.add(IndexMembership(index_name=("sp500", "nasdaq100")[n % 2], ticker=f"BLK{n:03d}",
                              joined_on=joined, removed_on=joined + timedelta(days=365),
                              source="imported"))
    s.flush()

    def change(index, ticker, action, effective, announced, **extra):
        return {"index": index, "ticker": ticker, "action": action, "announced_on": str(announced),
                "announced_session": "post", "effective_on": str(effective),
                "source": "SYNTHETIC index provider", "url": f"https://example.com/{ticker.lower()}",
                **extra}

    first = [change("nasdaq100", "IDXD", "add", date(2023, 12, 18), date(2023, 12, 8)),
             change("nasdaq100", "IDXE", "remove", date(2023, 12, 18), date(2023, 12, 8))]
    second = [change("sp500", "DEMO", "add", seen - timedelta(days=3), seen - timedelta(days=10),
                     uncertain=True, note="SYNTHETIC session"),
              change("sp500", "IDXB", "add", date(2024, 3, 18), date(2024, 3, 1)),
              change("nasdaq100", "IDXD", "add", date(2023, 12, 18), date(2023, 12, 8)),
              change("nasdaq100", "IDXE", "remove", date(2023, 12, 18), date(2023, 12, 11)),
              change("sp500", "NOPE", "add", date(2024, 3, 18), date(2024, 3, 1))]
    return {"index_first": json.dumps({"changes": first}, indent=1),
            "index_answer": json.dumps({"changes": second}, indent=1)}


def market_quote(symbol, stamp):
    """A market quote as the quote writer stores it (``quote_from_history`` on a provider
    response): +2% from the previous session's close of 25, the price paired with its time in
    ``source_time`` (now in the session, the last close after it) and the daily records ending
    with that session so far."""
    period, _ = stock_session(stamp)
    quoted = stamp if period == "regular" else min(session_bounds(last_completed_session(stamp))[1], stamp)
    day = quoted.astimezone(ET).date()
    start, end = session_bounds(day)
    records = [{"date": previous_session(day).isoformat(), "open": "25", "high": "25.1", "low": "24.9",
                "close": "25"},
               {"date": day.isoformat(), "open": "25.05", "high": "25.55", "low": "25.02", "close": "25.5"}]
    return quote_from_history(symbol, {
        "symbol": symbol, "fetched_at": stamp.isoformat(), "records": records,
        "metadata": {"regularMarketPrice": 25.5, "regularMarketTime": quoted.isoformat(),
                     "exchangeTimezoneName": "America/New_York",
                     "currentTradingPeriod": {"regular": {"start": start.isoformat(),
                                                          "end": end.isoformat()}}}})


def seed_season_prior(s, stamp):
    """Saved priors for the seasonality card's estimate, in ``season_prior.compute``'s shape."""
    from iirp.analysis import season_prior
    from iirp.models import PageSnapshot

    years = season_prior.window(stamp)
    months = [{"all": {"alpha": 10.6, "beta": 9.4, "stocks": 640, "median": "0.006000"},
               "sectors": {"information_technology": {
                   "alpha": 11.0 + month % 3, "beta": 9.0, "stocks": 80, "median": "0.012000"}}}
              for month in range(1, 13)]
    data = {"years": [years[0], years[-1]], "stocks": 640, "months": months}
    s.add(PageSnapshot(key=season_prior.key(years), kind=season_prior.KIND,
                       query={"years": data["years"]},
                       inputs={"month": stamp.astimezone(ET).strftime("%Y-%m")}, data=data,
                       read_at=stamp, expires_at=stamp))


def seed(output: Path):
    require_test_database()
    # Preserve synthetic daily history between clock scenarios. Only a newly
    # closed session needs appending; requests, results, filings and preferences
    # start fresh, without inserting the same history three times.
    retained = {"issuer", "security", "security_identifier", "long_price_series", "long_price_bar"}
    # Also includes installed extensions' models, loaded by the migration entry point.
    with engine().begin() as connection:
        connection.execute(text("TRUNCATE " + ",".join(
            '"' + table.name + '"' for table in Base.metadata.sorted_tables if table.name not in retained) + " CASCADE"))
    ensure_defaults()
    source_dir = settings().runtime_dir / "synthetic"
    source_dir.mkdir(parents=True, exist_ok=True)
    stamp = now()
    cutoff = last_completed_session(as_of=stamp)
    first = date(stamp.year - 10, 1, 1)
    days = sessions(first, cutoff)
    bars = [{"date": day.isoformat(), "open": str(25 + i % 30 / 100),
             "high": "26", "low": "24", "close": str(25.1 + i % 30 / 100),
             "volume": "100000", "status": "VALID"} for i, day in enumerate(days)]
    with session() as s, s.begin():
        seed_season_prior(s, stamp)
        defaults(s)
        for strategy in s.scalars(select(CollectionStrategy)):
            strategy.enabled = False
        xml_template = (ROOT / "scripts/e2e/ownership.xml").read_text()
        # Use the real parser and fact publication, including a changed-source revision.
        for index, ticker in enumerate(["DEMO", "SAMP", "TEST"]):
            xml = (xml_template.replace("2026-08-31", str(cutoff - timedelta(days=7)))
                   .replace("DEMO", ticker).replace("<issuerCik>123", f"<issuerCik>{123 + index}")
                   .replace("<transactionCode>P", "<transactionCode>S" if index == 1 else "<transactionCode>P"))
            if index == 1:
                xml = xml.replace("<transactionAcquiredDisposedCode><value>A",
                                  "<transactionAcquiredDisposedCode><value>D")
            accession = f"0000000123-26-{index + 1:06d}"
            for revision in range(2 if index == 0 else 1):
                content = xml.replace("25.25", "25.30") if revision else xml
                digest = hashlib.sha256(content.encode()).hexdigest()
                (source_dir / digest).write_text(content)
                s.add(SourceObject(sha256=digest, relative_path="synthetic/" + digest,
                                   byte_size=len(content), media_type="application/xml"))
                s.flush()
                url = f"https://www.sec.gov/Archives/edgar/data/123/{accession.replace('-', '')}/ownership.xml"
                persist_document(s, SimpleNamespace(id=None, target={}), {"filing": {
                    "accession": accession, "form": "4", "accepted_at": (stamp - timedelta(days=2)).isoformat(),
                    "filing_date": str(cutoff - timedelta(days=1)), "document_url": url,
                    "xml_payload": content, "xml_encoding": "utf8", "xml_sha256": digest,
                }}, {url: digest})
            if index == 0:
                original = s.scalar(select(TransactionEvent).where(
                    TransactionEvent.issuer_id == "0000000123", TransactionEvent.status == "CURRENT",
                    TransactionEvent.transaction_code == "P"))
                content = xml.replace("<documentType>4</documentType>", "<documentType>4/A</documentType>").replace("25.25", "25.35")
                digest = hashlib.sha256(content.encode()).hexdigest()
                (source_dir / digest).write_text(content)
                s.add(SourceObject(sha256=digest, relative_path="synthetic/" + digest,
                                   byte_size=len(content), media_type="application/xml"))
                s.flush()
                url = "https://www.sec.gov/Archives/edgar/data/123/000000012326000010/ownership.xml"
                persist_document(s, SimpleNamespace(id=None, target={}), {"filing": {
                    "accession": "0000000123-26-000010", "form": "4/A",
                    "accepted_at": (stamp - timedelta(days=1)).isoformat(),
                    "filing_date": str(cutoff), "document_url": url, "xml_payload": content,
                    "xml_encoding": "utf8", "xml_sha256": digest,
                }}, {url: digest})
                relation = next(item for item in s.scalars(select(AmendmentRelation).where(AmendmentRelation.action == "UNCONFIRMED", AmendmentRelation.accession == "0000000123-26-000010"))
                                if s.get(TransactionEvent, item.amended_event_id).transaction_code == "P")
                resolve_amendment(s, relation.id, "replace", original.id, {"note": "SYNTHETIC correction"})
            s.add(IndexConstituent(index_name="sp500", ticker=ticker, cik=f"{123 + index:010d}",
                                   name=f"SYNTHETIC {ticker}", industry="Information Technology",
                                   sub_industry="Application Software", classification="GICS", updated_at=stamp))
        # Filed DUALA/DUALB correspond to provider DUAL-A/DUAL-B; only DUAL-B is saved.
        # The trade is within the company page's six months, before the Insider overview's
        # longest period.
        filing_date_only(s, xml_template, source_dir, cutoff, days=120, ticker="DUALA, DUALB",
                         cik=140, owners=(903, 904))
        # A malformed filed ticker; SEC's ticker table lists NOG for the CIK.
        filing_date_only(s, xml_template, source_dir, cutoff, days=120, ticker="N O G",
                         cik=150, owners=(905, 906))
        s.get(Issuer, "0000000150").sec_tickers = "NOG"
        # A company reorganized under a new CIK: RORG's filings stay with the old issuer, whose
        # filed ticker is now historical.
        filing_date_only(s, xml_template, source_dir, cutoff, days=120, ticker="RORG",
                         cik=160, owners=(907, 908))
        s.get(Issuer, "0000000160").ticker = "RORG"
        s.merge(Issuer(id="0000000170", name="SYNTHETIC Reorganized Holdings", sec_tickers="RORG"))
        s.flush()
        s.merge(IssuerPredecessor(predecessor_id="0000000160", successor_id="0000000170",
                                  effective_date=cutoff - timedelta(days=30),
                                  source="succession_filing", evidence={"form": "8-K12B"}))
        split_ids = split_filings(s, xml_template, source_dir, cutoff)
        # Two companies without saved daily bars, sized at their trade price (Insider size filters).
        for ticker, cik, owners in (("SMLC", 181, (909, 910)), ("MICR", 182, (911, 912))):
            filing_date_only(s, xml_template, source_dir, cutoff, days=10, ticker=ticker, cik=cik,
                             owners=owners)
        # Neither has a GICS or Yahoo sector; SMLC's SIC code places it (prepackaged software).
        s.get(Issuer, "0000000181").sic = 7372
        from iirp.analysis.sectors import group_etfs, sector_etfs

        issuers = {"DEMO": 123, "SAMP": 124, "TEST": 125, "DUAL-B": 140, "SPLT": 191, "RVRS": 192}
        symbols = list(dict.fromkeys([*issuers, "^GSPC", "^NDX", "SPY", "QQQ",
                                      *sector_etfs(), *group_etfs(), "DIVA", "DIVB", "IDXD"]))
        securities = {}
        for ticker in symbols:
            security = s.scalar(select(Security).where(Security.symbol == ticker))
            if security is None:
                security = Security(symbol=ticker, name=f"SYNTHETIC {ticker}", instrument="EQUITY",
                                issuer_id=f"{issuers[ticker]:010d}" if ticker in issuers else None,
                                currency="USD", exchange="NYSE", calendar="XNYS", status="VERIFIED")
            if ticker == "IDXD":
                security.metadata_json = {"sector": "Technology"}
            s.add(security)
            s.flush()
            securities[ticker] = security
            series = s.scalar(select(LongPriceSeries).where(LongPriceSeries.security_id == security.id))
            previous = series.complete_through if series else None
            if series is None:
                series = LongPriceSeries(security_id=security.id, symbol=ticker, retain_from=first,
                                     start_date=first, end_date=cutoff, complete_through=cutoff,
                                     needs_full=False, fetched_at=stamp, attempted_at=stamp)
            series.end_date = series.complete_through = cutoff
            series.fetched_at = series.attempted_at = stamp
            s.add(series)
            s.flush()
            new_bars = [{"cache_id": series.id, "session_date": day,
                "open": bar["open"], "high": bar["high"], "low": bar["low"], "close": bar["close"],
                "volume": 100000, "status": "VALID"} for day, bar in zip(days, bars, strict=True)
                if previous is None or day > previous]
            if new_bars:
                s.execute(LongPriceBar.__table__.insert(), new_bars)
        s.flush()
        company_sizes(s, cutoff, stamp)
        ids = dividend_gaps(s, days)
        ids.update(split_ids)
        split_bars(s, days)
        ids.update(index_changes(s, cutoff))
        for instrument in INSTRUMENTS:
            s.add(MarketQuote(symbol=instrument.symbol, fetched_at=stamp,
                              data=market_quote(instrument.symbol, stamp)))
        # Stock quotes for the feed's companies, so trade rows show a current price and
        # the home quote line its states: DEMO is live in the session and closed at the
        # weekend, SAMP lags hours behind and is due again (delayed), TEST has none.
        # DUAL-B is the saved class the two-class company page reads.
        period, _ = stock_session(stamp)
        closing = session_bounds(last_completed_session(stamp))[1]
        regular = stamp - timedelta(minutes=1) if period == "regular" else min(closing - timedelta(seconds=2), stamp)
        quotes = [("DEMO", 25.4, regular), ("SAMP", 24.9, regular - timedelta(hours=3)),
                  ("DUAL-B", 25.4, regular), ("IDXD", 25.4, regular)]
        for symbol, value, quoted in quotes:
            data = stock_quote(symbol, {"regularMarketPrice": value, "regularMarketTime": quoted.timestamp(),
                                        "regularMarketPreviousClose": 25, "currency": "USD",
                                        # The session's open, high and low: the charts' provisional candle.
                                        "regularMarketOpen": 25.2, "regularMarketDayHigh": 25.6,
                                        "regularMarketDayLow": 25.05}, stamp)
            if symbol == "SAMP":
                data["next_refresh_at"] = (stamp - timedelta(minutes=1)).isoformat()
            s.add(MarketQuote(symbol=symbol, fetched_at=stamp, data=data))
        s.add_all(WatchlistItem(ticker=ticker, added_at=stamp - timedelta(days=10)) for ticker in ["DEMO", "SAMP"])
        for name, kind, status, age, params in [
            ("stalled_history", "sec_history", "RUNNING", 2, {}),
            ("old_weekly", "sec_history", "PARTIAL", 10, {"intent": "refresh"}),
            ("late_daily", "market_history", "PARTIAL", 2, {"long_prices": True}),
        ]:
            created = stamp - timedelta(days=age)
            policy = "sec" if kind == "sec_history" else "market"
            batch = Batch(request_id="synthetic-health-" + name,
                          scope_key="synthetic-health-" + name, title="SYNTHETIC " + name,
                          kind=kind, status=status, params=params, trigger="automatic",
                          policy_key=policy, created_at=created, updated_at=created)
            s.add(batch)
            s.flush()
            ids[name] = batch.id
        # The week before an item leaves "needs attention" runs on the database clock.
        database_now = s.scalar(text("SELECT now()"))
        ids["database_clock"] = database_now.isoformat()
        for hours, (name, status) in enumerate([("attention_partial", "PARTIAL"),
                                                ("attention_failed", "FAILED"),
                                                ("attention_failed_again", "FAILED")], 1):
            updated = database_now - timedelta(hours=hours)
            batch = Batch(request_id="synthetic-" + name, scope_key="synthetic-" + name,
                          title="SYNTHETIC " + name, kind="market_history", status=status,
                          params={"purpose": "monthly"}, trigger="manual",
                          created_at=updated, updated_at=updated)
            s.add(batch)
            s.flush()
            ids[name] = batch.id
            if status == "FAILED":
                s.add(AnalysisRequest(batch_id=batch.id, params=batch.params))
        for kind in ["monthly", "interval", "event_dates", "earnings"]:
            params = {"kind": "event_dates" if kind == "earnings" else kind, "tickers": ["DEMO"], "historical_years": 2,
                      "current_year": stamp.year, "cutoff_date": str(cutoff), "benchmark": None}
            if kind == "interval":
                params.update(start_mmdd="01-01", end_mmdd="01-31")
            if kind not in {"monthly", "interval"}:
                events = [{"ticker": "DEMO", "date": str(cutoff - timedelta(days=30)),
                           "session": "during", "name": "SYNTHETIC event", "context": []}]
                if kind == "earnings":
                    s.add(EarningsSource(symbol="DEMO", provider="sec_document", key="conflict-original",
                                        data={"accepted_at_header": f"{events[0]['date']}T16:41:00-04:00"}, fetched_at=stamp))
                    events = [{**events[0], "date": str(cutoff - timedelta(days=30 + i * 90)),
                               "session": "after_close" if i % 2 == 0 else "before_open",
                               "name": "SYNTHETIC earnings", "fiscal_year": stamp.year,
                               "fiscal_quarter": 3-i, "announced_at": None if i == 0 else str(cutoff - timedelta(days=30 + i * 90)) + ("T16:05:00-04:00" if i % 2 == 0 else "T07:00:00-04:00")}
                              for i in range(3)]
                if kind == "earnings":
                    # One stored 8-K is deliberately three sessions earlier than
                    # the AI fixture, exercising review without any source fetch.
                    sec_day = sessions(cutoff - timedelta(days=50), cutoff - timedelta(days=30))[-4]
                    from iirp.events.dates import ET
                    wall = datetime.combine(sec_day, datetime.min.time()).replace(hour=16, minute=5, tzinfo=ET)
                    stamp_sec = wall.astimezone(timezone.utc) - wall.utcoffset()
                    s.add(EarningsSource(symbol="DEMO", provider="sec_page", key="synthetic",
                        fetched_at=stamp, data={"rows": [{"form": "8-K", "items": "2.02",
                        "accessionNumber": "0000000123-26-900001", "filingDate": str(sec_day),
                        "acceptanceDateTime": stamp_sec.isoformat(), "primaryDocument": "synthetic.htm"}]}))
                event_set = EventSet(kind="earnings" if kind == "earnings" else "custom", title="SYNTHETIC earnings" if kind == "earnings" else "SYNTHETIC events", events=events)
                s.add(event_set)
                s.flush()
                params.update(event_kind=event_set.kind, events=events, n=5, title=event_set.title,
                              event_set_id=event_set.id)
            batch = Batch(request_id="synthetic-" + kind, scope_key=hashlib.sha256(kind.encode()).hexdigest(),
                          kind="market_history", title="SYNTHETIC analysis", params=params,
                          trigger="manual", status="SUCCEEDED")
            s.add(batch)
            s.flush()
            request = AnalysisRequest(batch_id=batch.id, params=params)
            s.add(request)
            s.flush()
            security = securities["DEMO"]
            s.add(RequestScope(batch_id=batch.id, symbol="DEMO", security_id=security.id,
                               start_date=first, end_date=cutoff, status="READY"))
            if kind in {"monthly", "interval"}:
                result = compute_research(params, bars, today=cutoff)
            else:
                result = analyze_events(params["events"], bars, n=5,
                                        cutoff=cutoff, kind=event_set.kind)
            if kind not in {"monthly", "interval"}:
                result.update(symbol="DEMO", price_fetched_at=stamp.isoformat())
            s.add(AnalysisResult(analysis_id=request.id, security_id=security.id, input_key=kind,
                                inputs={"price_fetched_at": stamp.isoformat()}, data=result,
                                expires_at=stamp + timedelta(hours=24)))
            ids[kind] = request.id
        s.flush()
        ids["transaction"] = s.scalar(select(TransactionEvent.id).where(
            TransactionEvent.status == "CURRENT", TransactionEvent.transaction_code == "P",
            TransactionEvent.issuer_id != "0000000140").limit(1))
        ids["filing_date_only"] = filing_date_only(s, xml_template, source_dir, cutoff)
        for path in sorted((ROOT / "frontend/src/features").glob("*/e2e/seed.py")):
            ids.update(runpy.run_path(str(path))["seed"](s, stamp, cutoff, securities))
        # Identity-only symbols exercise IME correction without any external source.
        for symbol in ["META", "NFLX", "V", "Z", "VZ", "NODATA", *[f"READY{i}" for i in range(20)]]:
            identity = s.scalar(select(Security).where(Security.symbol == symbol))
            if identity is None:
                identity = Security(symbol=symbol, name=f"SYNTHETIC {symbol}", instrument="EQUITY",
                                    currency="USD", calendar="XNYS", status="VERIFIED")
                s.add(identity)
                s.flush()
            if symbol == "NODATA":
                from iirp.jobs.handlers import _persist
                from iirp.storage.objects import save_object

                job = Job(kind="market_history", title="NODATA", idempotency_key="synthetic-empty-response",
                          target={"symbol": symbol, "security_id": identity.id,
                                  "start_date": str(first), "end_date": str(cutoff)}, status="RUNNING")
                s.add(job)
                s.flush()
                source = save_object(b"synthetic empty market response")
                _persist(s, job, {"records": []}, {"synthetic": source}, source)
    output.write_text(json.dumps({**ids, "clock": stamp.isoformat()}))
