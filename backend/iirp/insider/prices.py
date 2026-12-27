"""Insider display prices from reported facts and the existing expiring daily cache.

Every displayed price is checked against a reference: the close of the trade
day in the 24-hour daily cache, otherwise the latest stock quote. A missing or
non-positive price (option exercises, awards and other $0 rows) has nothing to
check and is "not_applicable". When no reference exists the price is
"unchecked" and shown as is. A reported price whose ratio
max(price / reference, reference / price) reaches the configured limit is
"mismatch": it stays visible as reported, and the overview leaves it out of
amount rankings and totals. Every Insider total, ranking and notice treats a trade worth more
than its company's market cap the same way ("outsized", ``iirp.insider.overview.size_checked``).
In the feed a line's amount leaves such rows out;
the as-filed amount of the line is given separately as "reported_amount".

Numbers leave the backend rounded for display: prices to 2 decimals (4 below
$1), amounts and percentages to 2 decimals, share counts without trailing zeros.
"""

import re
import tomllib
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache

from sqlalchemy import select

from iirp.analysis.insider_windows import provider_symbol
from iirp.config import ROOT
from iirp.insider.tickers import corrected, normalized_ticker, well_formed
from iirp.insider.typed import decimal_value
from iirp.models import (
    IndexConstituent,
    Issuer,
    LongPriceSeries,
    PriceCache,
    Security,
    now,
)

CENT = Decimal("0.01")
SUB_DOLLAR = Decimal("0.0001")
QUOTE_STATUS = {"LIVE": "live", "CLOSED": "closed", "STALE": "delayed", "NOT_FETCHED": "missing"}


@lru_cache
def overview_settings() -> dict:
    """List sizes and the price check ratio, from config/analysis-defaults.toml."""
    with (ROOT / "config/analysis-defaults.toml").open("rb") as source:
        return tomllib.load(source)["insider_overview"]


def _fixed(value, step):
    value = decimal_value(value)
    return None if value is None else format(value.quantize(step, ROUND_HALF_UP), "f")


def price_text(value):
    value = decimal_value(value)
    return None if value is None else _fixed(value, CENT if abs(value) >= 1 else SUB_DOLLAR)


def money_text(value):
    return _fixed(value, CENT)


def percent_text(value):
    return _fixed(value, CENT)


def shares_text(value):
    value = decimal_value(value)
    if value is None:
        return None
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


@lru_cache(maxsize=8192)
def display_ticker(*texts):
    """First usable symbol of the given ticker texts, in order (issuer's first).

    A filing may state several classes ("LEN, LEN.B"); the first valid one is
    used for display and quotes. Without any, the first text that is not a
    placeholder such as "NONE" is shown as written.
    """
    for text in texts:
        for token in re.split(r"[,;\s]+", text or ""):
            if normalized_ticker(token) and provider_symbol(token):
                return token.strip().upper()
    return next(filter(None, map(normalized_ticker, texts)), None)


def _class_key(code):
    """Compare filed class codes with separated provider forms (BFB and BF-B)."""
    return code.replace(".", "").replace("-", "")


def share_classes(text, *, exclude=None):
    """The codes a ticker text lists, in order and in Yahoo form ("LEN, LEN.B" → LEN, LEN-B).

    Only codes beginning like the first are classes, so words beside a code
    ("NYSE: KRC", "N O G") are not listed. Exclude the selected primary class,
    including equivalent filed/provider forms (BFB and BF-B).
    """
    codes = [symbol for token in re.split(r"[,;\s]+", text or "")
             if normalized_ticker(token) and (symbol := provider_symbol(token))]
    if not codes:
        return []
    first = codes[0]
    classes = dict.fromkeys([first, *(code for code in codes if code.startswith(first[:2]))])
    # A lone parsed token is not another class when a CIK mapping corrects it.
    if exclude and len(classes) == 1:
        return []
    return [code for code in classes if not exclude or _class_key(code) != _class_key(exclude)]


def issuer_code(text, *, preferred=None, mapped=(), sec=None):
    """One issuer code: a filed class in saved long prices/current indexes, then a
    CIK-linked security, then the first usable filed code. Single codes keep their spelling.

    ``preferred`` maps class comparison keys to saved symbols in provider form. A filed
    text that is not well formed is replaced by SEC's codes for the CIK (``sec``) first.
    """
    if corrected(text, sec) != text:
        return issuer_code(sec, preferred=preferred, mapped=mapped)
    if not re.search(r"[,;\s]", (text or "").strip()):
        return normalized_ticker(text)
    classes = share_classes(text)
    for code in classes:
        if selected := (preferred or {}).get(_class_key(code)):
            return selected
    for code in mapped:
        if normalized_ticker(code) and (symbol := provider_symbol(code)):
            return symbol
    return classes[0] if classes else normalized_ticker(text)


def issuer_code_context(s, texts):
    """Batch saved evidence for (CIK, filed ticker) pairs; no fetching or writes.

    SEC identity lookups already link securities to issuers by CIK. Unlinked
    securities cannot establish a mapping from a malformed filing ticker; SEC's
    codes for the CIK (``Issuer.sec_tickers``) replace a text that is not well formed.
    """
    texts = [(cik, text) for cik, text in texts if cik]
    malformed = {cik for cik, text in texts if not well_formed(text)}
    sec = dict(s.execute(select(Issuer.id, Issuer.sec_tickers).where(
        Issuer.id.in_(malformed), Issuer.sec_tickers.is_not(None))).all()) if malformed else {}
    ids = {cik for cik, text in texts if re.search(r"[,;\s]", corrected(text, sec.get(cik)) or "")}
    if not ids:
        return {cik: {"sec": codes} for cik, codes in sec.items()}
    symbols = list(s.scalars(select(LongPriceSeries.symbol).union(
        select(IndexConstituent.ticker).where(
            IndexConstituent.index_name.in_(["sp500", "nasdaq100"])))))
    linked = s.execute(select(Security.issuer_id, Security.symbol)
                       .where(Security.issuer_id.in_(ids))
                       .order_by(Security.symbol, Security.id)).all()
    # A guest's evidence leaves out the codes kept only for the owner (``long_prices.owner_only``):
    # which class is chosen, or a stock linked because it has a series, would tell a watched code.
    hidden = _owner_codes(s, [*symbols, *(symbol for _, symbol in linked)])
    preferred = {_class_key(code): code for text in sorted(symbols)
                 if text.upper() not in hidden
                 and normalized_ticker(text) and (code := provider_symbol(text))}
    mapped = {}
    for cik, symbol in linked:
        if symbol.upper() not in hidden:
            mapped.setdefault(cik, []).append(symbol)
    return {cik: {"preferred": preferred, "mapped": mapped.get(cik, ()), "sec": sec.get(cik)}
            for cik in ids | set(sec)}


def kept_class(s, cik, code):
    """The code a company's page reads: ``code``, or, when no daily prices of it are kept, the
    first class SEC lists for the company that has them. A filing may state only one class
    (BRK.A) while the index and its prices hold another (BRK-B). For a guest a class kept only
    for the owner counts as not kept."""
    own = provider_symbol(code)
    listed = [value for value in (s.scalar(select(Issuer.sec_tickers).where(
        Issuer.id == cik)) or "").split(", ") if value and value != own]
    if not own or not listed:
        return code
    kept = set(s.scalars(select(LongPriceSeries.symbol).where(
        LongPriceSeries.symbol.in_([own, *listed]), LongPriceSeries.active.is_(True),
        LongPriceSeries.end_date.is_not(None))))
    kept -= _owner_codes(s, kept)
    return code if own in kept else next((value for value in listed if value in kept), code)


def _owner_codes(s, codes):
    """For a guest (``iirp.access.for_guest``), the codes among these whose series is kept only
    for the owner, for whether it is kept at all (``long_prices.owner_only``); else none."""
    from iirp.access import for_guest
    from iirp.market.long_prices import owner_only

    return owner_only(s, codes, listed=True) if codes and for_guest() else set()


def quote_symbol(ticker):
    """Yahoo form of a display ticker (BRK.B → BRK-B); None when unusable."""
    return provider_symbol(ticker)


def daily_bars(s, keys):
    """(high, low, close) per (symbol, day) from live, valid 24-hour cache bars; for a guest, whose
    windows read a kept series as it is (``market.cache.ensure_prices``), also from the long-term
    bars a guest reads (not a series kept only for the owner)."""
    keys = {(symbol.replace(".", "-"), day) for symbol, day in keys if symbol and day}
    if not keys:
        return {}
    days = [day for _, day in keys]
    # A guest's estimates read the guests' caches only (``cache_models``).
    from iirp.market.cache import cache_models
    cache, bar = cache_models()
    rows = s.execute(
        select(Security.symbol, bar.session_date, bar.high, bar.low, bar.close)
        .join(cache, cache.security_id == Security.id)
        .join(bar, bar.cache_id == cache.id)
        .where(cache.expires_at > now(), bar.status == "VALID",
               Security.symbol.in_(sorted({symbol for symbol, _ in keys})),
               bar.session_date.between(min(days), max(days)))
        .order_by(Security.id)
    ).all()
    result = {}
    for symbol, day, high, low, close in rows:
        if (symbol, day) in keys:
            result.setdefault((symbol, day), (high, low, close))
    if cache is not PriceCache and (missing := keys - set(result)):
        result.update(_series_bars(s, missing))
    return result


def _series_bars(s, keys):
    """(high, low, close) per (symbol, day) from the active long-term series a guest reads."""
    from iirp.market.long_prices import owner_only
    from iirp.models import LongPriceBar

    symbols = {symbol for symbol, _ in keys}
    symbols -= owner_only(s, symbols)
    days = [day for symbol, day in keys if symbol in symbols]
    if not days:
        return {}
    rows = s.execute(
        select(LongPriceSeries.symbol, LongPriceBar.session_date, LongPriceBar.high,
               LongPriceBar.low, LongPriceBar.close)
        .join(LongPriceBar, LongPriceBar.cache_id == LongPriceSeries.id)
        .where(LongPriceSeries.active.is_(True), LongPriceSeries.symbol.in_(sorted(symbols)),
               LongPriceBar.status == "VALID", LongPriceBar.session_date.between(min(days), max(days))))
    return {(symbol, day): (high, low, close) for symbol, day, high, low, close in rows
            if (symbol, day) in keys}


def estimate_prices(s, keys, bars=None):
    """Typical price (high + low + close) / 3 with the day's range, for complete bars."""
    bars = daily_bars(s, keys) if bars is None else bars
    result = {}
    for key, (high, low, close) in bars.items():
        if all(value is not None for value in (high, low, close)) and 0 <= low <= close <= high:
            result[key] = ((high + low + close) / Decimal(3), low, high)
    return result


def mismatch_ratio_text():
    """The configured mismatch ratio as display text, e.g. "10"."""
    value = Decimal(str(overview_settings()["price_mismatch_ratio"]))
    return format(value.normalize(), "f")


def price_check(price, bar=None, quote=None, *, limit=None):
    """Compare a price with the trade day's cached close, else the latest quote."""
    limit = Decimal(str(overview_settings()["price_mismatch_ratio"] if limit is None else limit))
    price = decimal_value(price)
    if price is None or price <= 0:
        return {"status": "not_applicable", "ratio": None}
    close = decimal_value(bar[2]) if bar else None
    current = decimal_value((quote or {}).get("value"))
    reference = close if close is not None and close > 0 else (
        current if current is not None and current > 0 else None)
    if reference is None:
        return {"status": "unchecked", "ratio": None}
    ratio = max(price / reference, reference / price)
    return {"status": "mismatch" if ratio >= limit else "ok", "ratio": ratio}


def combined_check(checks):
    """One trader's line: any mismatch wins, then any amount above the market cap, then any
    unchecked price.

    Prices without anything to check are ignored; a line made only of them is
    "not_applicable".
    """
    checks = [check for check in checks if check["status"] != "not_applicable"]
    if not checks:
        return {"status": "not_applicable", "ratio": None}
    for status in ("mismatch", "outsized"):
        found = [check["ratio"] for check in checks if check["status"] == status]
        if found:
            return {"status": status, "ratio": max(found)}
    if any(check["status"] == "unchecked" for check in checks):
        return {"status": "unchecked", "ratio": None}
    return {"status": "ok", "ratio": None}


def price_comparison(price, quote=None, *, estimated=False, low=None, high=None, amount=None,
                     amount_estimated=False, check=None, reported_amount=None):
    current = decimal_value((quote or {}).get("value"))
    price = decimal_value(price)
    change = relation = None
    if current is not None and price is not None and price > 0:
        change = (current / price - 1) * 100
        relation = "near" if abs(change) <= 1 else "higher" if change > 0 else "lower"
    check = check or price_check(price)
    mismatch = check["status"] in ("mismatch", "outsized")
    return {"price": price_text(price), "estimated": estimated,
            "range_low": price_text(low), "range_high": price_text(high),
            "current_price": price_text(current),
            "change_percent": percent_text(change), "relation": relation,
            "quote_date": (quote or {}).get("as_of"),
            "quote_status": QUOTE_STATUS.get((quote or {}).get("status"), "missing"),
            "amount": money_text(amount), "amount_estimated": amount_estimated,
            "reported_amount": money_text(reported_amount),
            "price_check": check["status"],
            "mismatch_ratio": _fixed(check["ratio"], Decimal(1)) if mismatch else None,
            "foreign_listing": False}


def foreign_issuers(s, event_ids):
    """Issuers among these transactions whose filed security is a foreign listing
    (``FOREIGN_TITLE``), read from ``ix_event_foreign_listing`` alone. Its predicate is literal
    SQL: with a bound pattern a prepared statement's generic plan could not prove that the
    partial index applies."""
    from sqlalchemy import text

    from iirp.models import TransactionEvent
    from iirp.models.insider import FOREIGN_ROWS

    if not event_ids:
        return set()
    return set(s.scalars(select(TransactionEvent.issuer_id).distinct().where(
        TransactionEvent.id.in_(list(event_ids)), text(FOREIGN_ROWS))))


def effective_price(row, estimates):
    reported = row.get("reported_price")
    if reported is not None:
        return reported, False, row.get("price_range_low"), row.get("price_range_high")
    symbol = (row.get("ticker") or "").replace(".", "-")
    estimate = estimates.get((symbol, row.get("transaction_date")))
    return (estimate[0], True, estimate[1], estimate[2]) if estimate else (None, False, None, None)


def feed_prices(s, revision_ids):
    """Price comparisons for exactly the immutable revisions visible on screen."""
    from iirp.insider.overview import size_checked
    from iirp.insider.splits import adjust
    from iirp.insider.views import _trader_key
    from iirp.market.split_reads import saved_splits
    from iirp.market.stock_quotes import stock_quote_views
    from iirp.models import FeedRevision, Issuer, TransactionEvent

    # A group may contain more than the twenty compact transaction rows. Read its
    # immutable facts, so its trader average never silently omits those rows.
    revisions = list(s.scalars(select(FeedRevision).where(FeedRevision.id.in_(revision_ids))))
    issuers = {row.id: corrected(row.ticker, row.sec_tickers) for row in s.execute(
        select(Issuer.id, Issuer.ticker, Issuer.sec_tickers).where(
            Issuer.id.in_({revision.issuer_id for revision in revisions})))}
    pairs = [(revision, row) for revision in revisions
             for row in revision.data.get("transactions", [])]
    tickers = {id(row): display_ticker(issuers.get(revision.issuer_id), row.get("ticker"))
               for revision, row in pairs}
    symbols = {symbol for ticker in tickers.values() if (symbol := quote_symbol(ticker))}
    quotes = {item["symbol"]: item for item in stock_quote_views(s, sorted(symbols))}
    facts = {event.id: event for event in s.scalars(
        select(TransactionEvent).where(TransactionEvent.id.in_([row["id"] for _, row in pairs])))}
    bars = daily_bars(s, [(tickers[id(row)], facts[row["id"]].transaction_date)
                          for _, row in pairs if row["id"] in facts])
    estimates = estimate_prices(s, (), bars)
    splits = saved_splits(s, {quote_symbol(ticker) for ticker in tickers.values()})
    buckets = {}
    issuer_of = {}
    checked = []
    for revision, row in pairs:
        event = facts.get(row["id"])
        if event is None:
            continue
        bucket = buckets.setdefault(revision.id + ":" + _trader_key(row), [])
        issuer_of[revision.id + ":" + _trader_key(row)] = revision.issuer_id
        ticker = tickers[id(row)]
        data = {"ticker": ticker, "transaction_date": event.transaction_date,
                "reported_price": event.reported_price, "price_range_low": event.price_range_low,
                "price_range_high": event.price_range_high, "trade_shares": event.trade_shares,
                "shares_after": event.shares_after}
        # In today's shares, as the bars and quotes it is compared with (``insider.splits``).
        adjust([data], splits, symbol=lambda data: quote_symbol(data["ticker"]),
               day=lambda data: data["transaction_date"],
               prices=("reported_price", "price_range_low", "price_range_high"),
               shares=("trade_shares", "shares_after"))
        price, estimated, low, high = effective_price(data, estimates)
        symbol = quote_symbol(ticker)
        check = price_check(price, bars.get((symbol, event.transaction_date)), quotes.get(symbol))
        eligible = (row.get("status") == "CURRENT" and not row.get("is_amendment_update")
                    and not row.get("date_anomaly"))
        shares = data["trade_shares"]
        mismatch = check["status"] == "mismatch"
        counted = price * shares if price is not None and shares is not None and not mismatch \
            else None
        data.update(id=event.id, issuer_id=revision.issuer_id, symbol=symbol, price=price,
                    check=check, mismatch=mismatch, counted=counted if eligible else None)
        checked.append(data)
        bucket.append((price, shares, estimated, low, high, symbol, eligible, data))
    # Trades worth more than their company count as suspect prices too (``data["check"]``).
    size_checked(s, checked)
    foreign = foreign_issuers(s, facts)
    output = {}
    for key, trades in buckets.items():
        known = [(price, shares) for price, shares, *_ in trades
                 if price is not None and shares is not None]
        shares = sum((quantity for _, quantity in known), Decimal(0))
        known_value = (sum((price * quantity for price, quantity in known), Decimal(0))
                       if known else None)
        if known_value is not None and shares > 0:
            price = known_value / shares
        else:
            price = trades[0][0] if len(trades) == 1 else None
        eligible = [(item[0], item[1], item[7]["mismatch"]) for item in trades
                    if item[0] is not None and item[1] is not None and item[6]]
        counted = [(price, quantity) for price, quantity, suspect in eligible if not suspect]
        amount = (sum((price * quantity for price, quantity in counted), Decimal(0))
                  if counted else None)
        # The as-filed amount of a line with a suspect price, shown greyed out
        # next to the counted amount, which leaves those rows out.
        reported = (sum((price * quantity for price, quantity, _ in eligible), Decimal(0))
                    if any(suspect for *_, suspect in eligible) else None)
        estimated = any(item[2] for item in trades)
        lows = [item[3] for item in trades if item[3] is not None]
        highs = [item[4] for item in trades if item[4] is not None]
        output[key] = price_comparison(price, quotes.get(trades[0][5]), estimated=estimated,
                                       low=min(lows) if lows else None,
                                       high=max(highs) if highs else None,
                                       amount=amount, amount_estimated=estimated,
                                       reported_amount=reported,
                                       check=combined_check(item[7]["check"] for item in trades))
        output[key]["foreign_listing"] = issuer_of[key] in foreign
    return {"items": output, "price_mismatch_ratio": mismatch_ratio_text()}
