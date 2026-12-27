"""Approximate Nasdaq-100 sector returns from current members and local prices only."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from iirp.analysis.sectors import (
    CHANGE_STEP,
    _decimal,
    ranks,
    sector_ids,
    today_change,
    today_sessions,
)
from iirp.market.cache import display_caches
from iirp.market.classification import sectors_of
from iirp.market.company_size import lookup, per_listed_share
from iirp.market.stock_quotes import stock_quote_views
from iirp.models import (
    IndexMembership,
    LongPriceBar,
    LongPriceSeries,
    PriceCacheBar,
    Security,
    now,
)

# Query batches, not coverage limits: every current member is included.
READ_BATCH = 25


def current_members(s):
    """Open membership intervals, using ux_index_membership_open (no history scan)."""
    return list(s.execute(select(IndexMembership.ticker, IndexMembership.cik).where(
        IndexMembership.index_name == "nasdaq100", IndexMembership.removed_on.is_(None))
        .order_by(IndexMembership.ticker)))


def member_companies(s, members):
    """Each member's company (CIK): its saved security's, else the list's. The list names none
    for foreign companies and Alphabet's former one for GOOG, so their shares were not found."""
    saved = {}
    for symbol, issuer_id in s.execute(select(Security.symbol, Security.issuer_id).where(
            Security.symbol.in_([row.ticker for row in members])).order_by(Security.id)):
        saved.setdefault(symbol, issuer_id)
    return {row.ticker: saved.get(row.ticker) or row.cik for row in members}


def _closes(s, caches, days):
    result = defaultdict(dict)
    for bar, long_term in ((LongPriceBar, True), (PriceCacheBar, False)):
        ids = [row.id for row in caches.values()
               if isinstance(row, LongPriceSeries) == long_term]
        if ids:
            for identifier, day, close in s.execute(select(
                    bar.cache_id, bar.session_date, bar.close).where(
                        bar.cache_id.in_(ids), bar.session_date.in_(days), bar.status == "VALID")):
                if (value := _decimal(close)) is not None:
                    result[identifier][day] = value
    return result


def _inputs(s, members, at, days, companies, classes):
    """At most 25 securities' two-session bars and primary-key facts per query batch. A share
    count is the whole company's, so its member classes (``classes``) take an equal part each."""
    symbols = [row.ticker for row in members]
    sectors = sectors_of(s, symbols)
    quotes = {row["symbol"]: row for row in stock_quote_views(s, symbols)}
    securities = {}
    for symbol, identifier in s.execute(select(Security.symbol, Security.id).where(
            Security.symbol.in_(symbols)).order_by(Security.id)):
        securities.setdefault(symbol, identifier)
    caches = display_caches(s, securities.values(), at=at)
    closes = _closes(s, caches, days[1:3])
    stocks, shares = lookup(s, symbols=symbols, ciks=filter(None, map(companies.get, symbols)),
                            at=at)
    for member in members:
        symbol = member.ticker
        quote = quotes[symbol]
        cache = caches.get(securities.get(symbol))
        recent = closes.get(cache.id, {}) if cache else {}
        today = today_change(recent, None, quote, at, days=days)
        # Never mix yesterday's return into today's intraday basket.
        if days[0] == "regular" and today["mode"] != "intraday":
            today = {**today, "value": None}
        base = recent.get(date.fromisoformat(today["start_date"]))
        if base is None and today["value"] is not None:
            base = _decimal(quote.get("previous_close"))
        company = companies[symbol]
        count = shares.get(company)
        amount = _decimal(count.shares) / per_listed_share(symbol) if count else None
        stock = stocks.get(symbol)
        # Reuse the split-adjusted count derived from this same company_shares fact.
        if (count and stock and stock.cik == company and stock.shares_as_of == count.as_of
                and stock.close_on <= date.fromisoformat(today["end_date"])):
            amount = _decimal(stock.shares) or amount
        if amount:
            amount /= classes[company]
        yield {"symbol": symbol, "sector": sectors.get(symbol), "today": today,
               "capital": amount * base if amount and base else None,
               "has_shares": amount is not None,
               "updated_at": (today["as_of"] if today["mode"] == "intraday" else
                              cache.fetched_at.isoformat() if cache else quote.get("fetched_at"))}


def weighted_sector(rows, *, mode, start, end):
    """Missing counts each get 1/n; known caps divide the remaining k/n proportionally.

    n is the number with a return for this session. Missing returns never enter the
    denominator. Contributions are signed return fractions, sorted by absolute impact.
    """
    available = [row for row in rows if row["today"]["value"] is not None]
    known = [row for row in available if row["capital"] is not None]
    total = sum((row["capital"] for row in known), Decimal(0))
    contributions = []
    for row in available:
        weight = (Decimal(len(known)) / len(available) * row["capital"] / total
                  if total and row["capital"] is not None else Decimal(1) / len(available))
        change = Decimal(row["today"]["value"])
        contributions.append({"symbol": row["symbol"], "weight": str(weight),
                              "change": str(change), "contribution": str(weight * change)})
    value = sum((Decimal(row["contribution"]) for row in contributions), Decimal(0))
    times = [row["updated_at"] for row in available if row["updated_at"]]
    updated = min(times, default=None)  # Oldest contributing observation, never calculation time.
    return {"member_count": len(rows), "quoted_count": len(available),
            "missing_shares_count": sum(not row["has_shares"] for row in rows),
            "fallback_count": len(available) - len(known),
            "contributors": sorted(contributions, key=lambda row: (
                -abs(Decimal(row["contribution"])), row["symbol"]))[:3],
            "updated_at": updated,
            "today": {"value": format(value.quantize(CHANGE_STEP), "f") if available else None,
                      "mode": mode, "start_date": str(start), "end_date": str(end),
                      "status": "available" if available else "missing",
                      "as_of": updated if mode == "intraday" else None,
                      "delayed": any(row["today"]["delayed"] for row in available)}}


def performance(s, *, at=None):
    """All eleven sectors, including empty ones; no jobs, writes or provider calls."""
    at = at or now()
    days = today_sessions(at)
    members = current_members(s)
    companies = member_companies(s, members)
    classes = Counter(companies.values())
    grouped = defaultdict(list)
    for offset in range(0, len(members), READ_BATCH):
        for row in _inputs(s, members[offset:offset + READ_BATCH], at, days,
                           companies, classes):
            grouped[row["sector"]].append(row)
    intraday = days[0] == "regular"
    start, end = (days[1], at.date()) if intraday else (days[2], days[1])
    items = [{"id": sector, **weighted_sector(grouped[sector],
              mode="intraday" if intraday else "close", start=start, end=end)}
             for sector in sector_ids()]
    ranking = ranks({item["id"]: item["today"]["value"] for item in items})
    for item in items:
        item["rank"] = ranking[item["id"]]
    items.sort(key=lambda item: (item["rank"] or 99, item["id"]))
    return {"as_of": at.isoformat(), "market_period": days[0],
            "last_completed_session": str(days[1]), "items": items,
            "member_count": len(members), "unclassified_count": len(grouped[None]),
            "quote_symbols": [row.ticker for row in members]}
