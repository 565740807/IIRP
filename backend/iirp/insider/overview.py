"""Fact-only Insider overview with explicit P/S, calendar-day and filing-role rules.

Trades group by issuer. The ticker shown and quoted is the first usable symbol
of the issuer's ticker, else of the ticker the filing states. Each trade's
price is checked (see ``iirp.insider.prices``); a "mismatch" price stays
visible but is left out of amount rankings, amount totals and averages, and
every affected list or company reports how many trades were left out. A trade worth
more than its company's market cap is treated the same way (``size_checked``, which
every Insider total, ranking and notice applies).

Every list returns at most its configured number of rows plus its full count.
"""

import re
from collections import defaultdict
from contextvars import ContextVar
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import Text, and_, cast, func, literal, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY

from iirp.analysis.calendar import ET
from iirp.insider.prices import (
    combined_check,
    daily_bars,
    display_ticker,
    effective_price,
    estimate_prices,
    foreign_issuers,
    mismatch_ratio_text,
    money_text,
    overview_settings,
    percent_text,
    price_check,
    price_comparison,
    quote_symbol,
    shares_text,
)
from iirp.insider.routine import trade_labels
from iirp.insider.splits import in_today_shares
from iirp.insider.tickers import PLAIN, corrected
from iirp.insider.typed import decimal_value
from iirp.insider.views import _owner_view
from iirp.market.stock_quotes import stock_quote_views
from iirp.models import (
    Filing,
    FilingOwner,
    IndexConstituent,
    IndexConstituentState,
    Issuer,
    TransactionEvent,
    now,
)
from iirp.models.insider import OVERVIEW_ROWS, TRADE_ROWS

COMPANY_SORTS = ("net_buy", "net_sell", "buy", "sell", "people")


def index_predicate(issuer_id, ticker, index):
    if index == "all":
        return True
    members = IndexConstituent
    by_cik = select(members.cik).where(members.index_name == index, members.cik.is_not(None))
    by_ticker = select(func.replace(members.ticker, ".", "-")).where(members.index_name == index)
    return or_(issuer_id.in_(by_cik), func.replace(ticker, ".", "-").in_(by_ticker))


def index_status(s):
    from iirp.messages import msg

    states = {item.index_name: item for item in s.scalars(select(IndexConstituentState))}
    result = []
    for name in ("sp500", "nasdaq100"):
        state = states.get(name)
        error = state.error if state else None
        result.append({
            "index_name": name,
            "updated_at": state.updated_at.isoformat() if state and state.updated_at else None,
            "error": msg(error["code"], **error.get("params", {})) if error else None,
        })
    return result


def clusters(rows, days=7, people=2, exclude_plans=False):
    """Newest qualifying window per issuer. Seven days includes d−6 through d.

    Every transaction in the same company/side/window counts once, even if a
    joint filing names multiple owners. Distinct owners count once per window.
    """
    grouped = defaultdict(list)
    for row in rows:
        if not exclude_plans or not row["is_plan"]:
            grouped[row["issuer_id"]].append(row)
    result = []
    for trades in grouped.values():
        trades.sort(key=lambda row: (row["transaction_date"], row["id"]))
        for end in sorted({row["transaction_date"] for row in trades}, reverse=True):
            first = end - timedelta(days=days - 1)
            window = [row for row in trades if first <= row["transaction_date"] <= end]
            if len({owner for row in window for owner in row["owner_ids"]}) >= people:
                result.append(window)
                break
    return result


def _sum(rows):
    """Total of the counted amounts; None when no trade on this side has one."""
    values = [row["counted"] for row in rows if row["counted"] is not None]
    return sum(values, Decimal(0)) if values else None


def _people(rows):
    return len({owner for row in rows for owner in row["owner_ids"]})


def _average(rows, quote):
    known = [row for row in rows if row["counted"] is not None and row["trade_shares"]]
    shares = sum((row["trade_shares"] for row in known), Decimal(0))
    amount = _sum(known)
    average = amount / shares if amount is not None and shares > 0 else None
    return price_comparison(average, quote, estimated=any(row["estimated"] for row in known),
                            check=combined_check(row["check"] for row in known))


def company_totals(rows):
    """Raw per-company numbers; formatting happens once, for returned rows only."""
    buys = [row for row in rows if row["transaction_code"] == "P"]
    sales = [row for row in rows if row["transaction_code"] == "S"]
    buy, sell = _sum(buys), _sum(sales)
    # An absent side is zero; an observed side without any counted amount stays unknown.
    known = (not buys or buy is not None) and (not sales or sell is not None)
    net = (buy or Decimal(0)) - (sell or Decimal(0)) if known else None
    return {"rows": rows, "buys": buys, "sales": sales, "buy": buy, "sell": sell, "net": net,
            "people": _people(rows), "buy_people": _people(buys), "sell_people": _people(sales),
            "start": min(row["transaction_date"] for row in rows),
            "end": max(row["transaction_date"] for row in rows)}


def company_view(totals, quotes):
    rows = totals["rows"]
    first = next((row for row in rows if row["symbol"]), rows[0])
    quote = quotes.get(first["symbol"])
    return {"issuer_id": first["issuer_id"], "name": first["name"], "ticker": first["ticker"],
            "issuer_ticker_raw": first["issuer_ticker_raw"],
            "people": totals["people"],
            "buy_people": totals["buy_people"], "sell_people": totals["sell_people"],
            "buy_amount": money_text(totals["buy"]), "sell_amount": money_text(totals["sell"]),
            "net_amount": money_text(totals["net"]),
            "amount_estimated": any(row["estimated"] for row in rows),
            "missing_price_rows": sum(row["amount"] is None for row in rows),
            "price_mismatch_rows": sum(row["mismatch"] for row in rows),
            "buy_price": _average(totals["buys"], quote),
            "sell_price": _average(totals["sales"], quote),
            "start_date": totals["start"].isoformat(), "end_date": totals["end"].isoformat()}


def _descending(value):
    """Sort key part: larger first, unknown last."""
    return (value is None, -(value if value is not None else 0))


def company_sort_key(order):
    def key(totals):
        if order == "net_sell":
            rank = (totals["net"] is None, totals["net"] if totals["net"] is not None else 0)
        elif order == "buy":
            rank = _descending(totals["buy"])
        elif order == "sell":
            rank = _descending(totals["sell"])
        elif order == "people":
            gross = (totals["buy"] or 0) + (totals["sell"] or 0)
            rank = (-totals["people"], *_descending(gross))
        else:
            rank = _descending(totals["net"])
        return (*rank, totals["rows"][0]["issuer_id"])
    return key


def cluster_sort_key(side):
    """Newest window end first, then more insiders, then the larger amount."""
    def key(totals):
        people = totals["sell_people" if side == "S" else "buy_people"]
        amount = totals["sell" if side == "S" else "buy"]
        return (-totals["end"].toordinal(), -people, *_descending(amount),
                totals["rows"][0]["issuer_id"])
    return key


def overview_rows_clause(rows=OVERVIEW_ROWS):
    """The index predicate OVERVIEW_ROWS (or ``rows``, another one such as TRADE_ROWS),
    qualified with the table name."""
    qualified = re.sub(r"\b(status|transaction_code|data)\b", r"transaction_event.\1", rows)
    return text(qualified)


def filing_visible(accession):
    """The filing of a row's ``accession`` is visible. Every event names an existing filing
    (a foreign key), so this keeps the rows a join on ``filing.visible IS TRUE`` keeps, but
    checks only the few hidden filings (``ix_filing_hidden``) instead of reading the filing
    of every row."""
    hidden = select(Filing.accession).where(Filing.accession == accession,
                                            Filing.visible.isnot(True))
    return ~hidden.exists()


def _section(items, total, mismatched=0):
    return {"total": total, "items": items, "price_mismatch_rows": mismatched}


def ticker_tokens(*texts):
    """Every stated class of the given ticker texts, upper case, "." read as "-"."""
    return {token.upper().replace(".", "-")
            for text in texts for token in re.split(r"[,;\s]+", text or "") if token}


def states_any(text, tickers):
    """SQL: the ticker text states one of ``tickers`` (keys as ``ticker_tokens`` gives them)
    in any of its classes; never true for an empty list."""
    stated = func.upper(func.replace(text, ".", "-"))
    return func.regexp_split_to_array(stated, r"[,;\s]+").op("&&")(literal(sorted(tickers), ARRAY(Text)))


def listed_as_any(tickers):
    """SQL: the issuer's filed ticker text is not one plain code, and SEC's codes for its CIK
    state one of ``tickers``: the pages show it by them ("(SIRI)" as SIRI)."""
    return and_(Issuer.sec_tickers.is_not(None),
                or_(Issuer.ticker.is_(None), ~Issuer.ticker.regexp_match(PLAIN)),
                states_any(Issuer.sec_tickers, tickers))


def names_any(tickers, *filed):
    """SQL: one of ``tickers`` finds the company: its ticker or one of the ``filed`` texts states
    it, or SEC lists it so (``listed_as_any``)."""
    return or_(states_any(func.concat_ws(" ", Issuer.ticker, *filed), tickers),
               listed_as_any(tickers))


def company_codes(ticker, sec, *filed):
    """The codes ``names_any`` finds a company by: its ticker text, SEC's codes, filed texts."""
    plain = ticker and re.search(PLAIN, ticker)
    return ticker_tokens(ticker, None if plain else sec, *filed)


def owner_trade_ids(s, owners, *window):
    """Ids of the ``TRADE_ROWS`` that name one of ``owners`` (CIKs) and whose acceptance
    meets ``window`` (conditions on ``TransactionEvent.accepted_at``).

    They come from ix_event_accepted_trades alone: the window is a range of the index and
    the owners are checked in its copy of owner_ids. ``jsonb_exists_any`` is ``?|`` as a
    function, which the GIN index on owner_ids cannot serve, so the plan never rests on
    that index's row estimate; the predicate is literal SQL so that a prepared statement's
    generic plan can use the partial index."""
    event = TransactionEvent
    found = select(event.id).where(
        text(TRADE_ROWS), *window,
        func.jsonb_exists_any(event.owner_ids, cast(sorted(owners), ARRAY(Text))))
    return s.scalars(found).all()


def accepted_day(day):
    """SQL: the trade was accepted by SEC on ``day`` (US Eastern), a range of
    ix_event_accepted_trades."""
    start = datetime.combine(day, time(), ET)
    return and_(TransactionEvent.accepted_at >= start,
                TransactionEvent.accepted_at < datetime.combine(day + timedelta(days=1), time(), ET))


def _rows(s, *, index="all", days, role="all", exclude_plans=False, at, tickers=None,
          issuer=None, issuers=None, accepted=False):
    """Window rows: traded over the last ``days`` days, or with ``accepted`` filed today
    (accepted on ``at``'s US Eastern day, whatever the trade day). ``tickers`` (keys as
    ``ticker_tokens`` gives them) keeps the rows whose issuer ticker or filing ticker
    states one of them, or whose issuer SEC lists by it (``names_any``), ``issuer``
    one issuer's (with its predecessors', ``iirp.market.predecessors``), ``issuers`` the rows
    filed under these issuer ids alone (a range each of ``ix_event_overview_issuer``)."""
    end = at.astimezone(ET).date()
    event = TransactionEvent
    window = accepted_day(end) if accepted else \
        event.transaction_date.between(end - timedelta(days=days - 1), end)
    # Every selected column and every condition except the accepted-date check
    # is covered by the partial index ix_event_overview, so the rows come from
    # that index alone instead of from the wide JSONB rows. The index predicate
    # is literal SQL: with bound parameters a prepared statement's generic plan
    # could not prove that the partial index applies.
    statement = select(
        event.id, event.issuer_id, event.accession, event.accepted_at, event.version_id,
        event.transaction_date, event.transaction_code, event.trade_shares, event.reported_price,
        event.is_plan, event.is_ceo, event.is_cfo, event.is_president, event.is_chair,
        event.owner_ids,
        event.price_range_low, event.price_range_high, event.shares_after,
        Issuer.name, Issuer.ticker.label("issuer_ticker"), Issuer.sec_tickers, event.filing_ticker,
    ).join(Issuer, Issuer.id == event.issuer_id).where(
        overview_rows_clause(), filing_visible(event.accession), window,
        event.transaction_date <= func.date(func.timezone("America/New_York", event.accepted_at)),
        index_predicate(event.issuer_id, func.coalesce(event.filing_ticker, Issuer.ticker), index),
    )
    if tickers is not None:
        statement = statement.where(names_any(tickers, event.filing_ticker))
    if issuer is not None:
        # The issuer's rows and its predecessors' before they were replaced.
        from iirp.market.predecessors import issuer_rows

        statement = statement.where(issuer_rows(s, issuer, day=event.transaction_date))
    if issuers is not None:
        statement = statement.where(event.issuer_id.in_(sorted(issuers)))
    if exclude_plans:
        statement = statement.where(event.is_plan.is_(False))
    if role == "executive":
        statement = statement.where(or_(event.is_ceo, event.is_cfo, event.is_president))
    elif role == "director":
        statement = statement.where(event.is_director.is_(True))
    elif role == "ten_percent":
        statement = statement.where(event.is_ten_percent.is_(True))
    return [_shown_issuer_ticker(dict(row)) for row in s.execute(statement).mappings()]


def _shown_issuer_ticker(row):
    """Read SEC's codes in place of an issuer ticker that is not well formed; keep the filed text.
    ``codes``: every code that finds the row's company (``company_codes``)."""
    filed, sec = row["issuer_ticker"], row.pop("sec_tickers")
    row["codes"] = company_codes(filed, sec, row["filing_ticker"])
    row["issuer_ticker"] = corrected(filed, sec)
    row["issuer_ticker_raw"] = filed if filed != row["issuer_ticker"] else None
    return row


def company_sectors(s, rows, *, sic=False):
    """Issuer → (sector id, industry group id), each possibly None, from the saved
    classification (``iirp.market.classification.SavedSectors``), by the code of
    the issuer's latest row that states one; ``sic``: with a sector approximated from the SIC
    code for an issuer that has no other (group ``SIC``)."""
    from iirp.market.classification import SavedSectors

    latest = {}
    for row in rows:
        ticker = display_ticker(row["issuer_ticker"], row["filing_ticker"])
        order = (row["transaction_date"], row["id"])
        if ticker and (row["issuer_id"] not in latest or order > latest[row["issuer_id"]][0]):
            latest[row["issuer_id"]] = (order, ticker)
    issuers = {row["issuer_id"] for row in rows}
    saved = SavedSectors(s, [quote_symbol(ticker) for _, ticker in latest.values()],
                         issuers if sic else ())
    return {issuer: saved.of(issuer, latest[issuer][1] if issuer in latest else None)
            for issuer in issuers}


# A row's filed prices and share counts (``iirp.insider.splits``).
SPLIT_PRICES = ("reported_price", "price_range_low", "price_range_high")
SPLIT_SHARES = ("trade_shares", "shares_after")
# While set (``iirp.overview_snapshots``), what each ``_priced`` call read besides the trades:
# the codes whose 24-hour bars it looked up and, for each price checked against the latest
# quote (no bar that day), the code, the price and the result.
PRICE_READS: ContextVar[dict | None] = ContextVar("price_reads", default=None)


def _priced(s, rows, settings):
    """Add display ticker, price, amount and price check to each row; return quotes."""
    reads = PRICE_READS.get()
    for row in rows:
        row["ticker"] = display_ticker(row["issuer_ticker"], row["filing_ticker"])
        row["symbol"] = quote_symbol(row["ticker"])
    # Filed prices and share counts in today's shares, as the bars they are checked against.
    in_today_shares(s, rows, symbol=lambda row: row["symbol"], prices=SPLIT_PRICES,
                    shares=SPLIT_SHARES)
    bars = daily_bars(s, [(row["symbol"], row["transaction_date"]) for row in rows])
    estimates = estimate_prices(s, (), bars)
    symbols = sorted({row["symbol"] for row in rows} - {None})
    quotes = {item["symbol"]: item for item in stock_quote_views(s, symbols)}
    limit = settings["price_mismatch_ratio"]
    for row in rows:
        price, estimated, low, high = effective_price(row, estimates)
        shares = row["trade_shares"]
        amount = price * shares if price is not None and shares is not None else None
        check = price_check(price, bars.get((row["symbol"], row["transaction_date"])),
                            quotes.get(row["symbol"]), limit=limit)
        mismatch = check["status"] == "mismatch"
        row.update(price=price, estimated=estimated, low=low, high=high, amount=amount,
                   check=check, mismatch=mismatch, counted=None if mismatch else amount)
        if reads is not None and price is not None and (
                row["symbol"], row["transaction_date"]) not in bars:
            reads["checks"].append([row["symbol"], str(price), check["status"]])
    if reads is not None:
        reads["symbols"].update(symbols)
    return quotes


def _holding_change(row):
    after, shares = decimal_value(row["shares_after"]), row["trade_shares"]
    before = after - shares if after is not None and shares is not None else None
    return shares / before * 100 if before is not None and before > 0 else None


def _largest_shares(rows):
    """Issuer → the most shares any of its rows moves or leaves its filer holding."""
    largest = {}
    for row in rows:
        for value in (row.get("trade_shares"), decimal_value(row.get("shares_after"))):
            if value is not None and value > largest.get(row["issuer_id"], 0):
                largest[row["issuer_id"]] = value
    return largest


def company_sizes(s, rows, at=None):
    """Issuer → its size (``iirp.market.company_size.size_view``): from the saved series of its
    newest row's code, else its share count times its newest counted trade price.

    A count below the shares one of the company's rows moves or leaves its filer holding is not
    the count of the shares traded (a subsidiary's cover page of 10 shares after its parent took
    over the listing, a count filed in thousands): the size keeps its price and volume but has
    no count and no market cap."""
    from iirp.market.company_size import lookup, size_view

    newest, priced = {}, {}
    # A row dated after its own acceptance (a company page's headline) has no trade day.
    for row in sorted(rows, key=lambda row: (row["transaction_date"] or date.min, row["id"])):
        newest[row["issuer_id"]] = row
        if row["counted"] is not None:
            priced[row["issuer_id"]] = row["price"]
    stocks, shares = lookup(s, symbols=[row["symbol"] for row in newest.values() if row["symbol"]],
                            ciks=list(newest), at=at)
    largest = _largest_shares(rows)
    sizes = {}
    for issuer, row in newest.items():
        size = size_view(stocks.get(row["symbol"]), shares.get(issuer), priced.get(issuer),
                         row["symbol"])
        if size["shares"] and largest.get(issuer, 0) > size["shares"]:
            size.update(market_cap=None, shares=None, shares_source=None, shares_as_of=None)
            if size["basis"] == "trade_price":
                size["basis"] = None
        sizes[issuer] = size
    return sizes


def outsized(rows, sizes, ratio, since=None):
    """Treat as a price mismatch each counted trade worth more than ``ratio`` times its company's
    market cap while it moves no more shares than the count the cap uses: the excess comes from
    the reported price. Its check becomes "outsized" with the amount's multiple of the cap. A
    company without a market cap or share count is not checked, nor a trade dated before
    ``since``: today's market cap says nothing about the price of an old trade."""
    for row in rows:
        size = sizes[row["issuer_id"]]
        cap, count, amount, shares = (size["market_cap"], size["shares"], row["counted"],
                                      row["trade_shares"])
        if not cap or not count or amount is None or shares is None or shares > count:
            continue
        if since is not None and (row["transaction_date"] or date.min) < since:
            continue
        if amount > cap * ratio:
            row.update(check={"status": "outsized", "ratio": amount / cap}, mismatch=True,
                       counted=None)


def size_checked(s, rows, *, at=None, settings=None):
    """The rule every Insider amount total, ranking and notice applies after the price check
    (``_priced``): read each company's size (``company_sizes``) and leave out of the counted
    amounts the trades worth more than their company (``outsized``). Rows carry ``issuer_id``,
    ``id``, ``symbol``, ``transaction_date``, ``trade_shares``, ``price``, ``counted``, ``check``
    and ``mismatch``, and may carry ``shares_after``. Returns the sizes by issuer."""
    if not rows:
        return {}
    settings = settings or overview_settings()
    sizes = company_sizes(s, rows, at)
    since = (at or now()).astimezone(ET).date() - timedelta(days=settings["amount_cap_days"])
    outsized(rows, sizes, Decimal(str(settings["amount_cap_ratio"])), since)
    return sizes


def priced(s, rows, settings=None, *, at=None):
    """``_priced`` and then ``size_checked``: each row's price, amount and checks; returns the
    quotes."""
    settings = settings or overview_settings()
    quotes = _priced(s, rows, settings)
    size_checked(s, rows, at=at, settings=settings)
    return quotes


# Each size filter's query parameter and the size value it compares.
SIZE_FILTERS = {"min_market_cap": "market_cap", "min_price": "price",
                "min_dollar_volume": "dollar_volume"}


def size_filtered(rows, sizes, minimums):
    """(rows kept, rows hidden, hidden rows lacking a value). Off filters (0) keep every row;
    while one is on, a row whose company lacks its value does not pass."""
    active = [(SIZE_FILTERS[name], value) for name, value in minimums.items() if value > 0]
    if not active:
        return rows, 0, 0
    kept, missing = [], 0
    for row in rows:
        size = sizes[row["issuer_id"]]
        if any(size[field] is None for field, _ in active):
            missing += 1
        elif all(size[field] >= value for field, value in active):
            kept.append(row)
    return kept, len(rows) - len(kept), missing


def overview(s, *, index="all", days=30, role="all", min_amount=Decimal(0), exclude_plans=False,
             cluster_days=7, cluster_people=2, exclude_cluster_plans=True,
             company_sort="net_buy", company_limit=None, sector="all", watchlist=False, at=None,
             min_market_cap=Decimal(0), min_price=Decimal(0), min_dollar_volume=Decimal(0),
             chunk_days=None, checkpoint=None):
    """``days`` is a number of trade days or "today": the trades filed today (``_rows``).
    ``sector`` is "all", a sector id (with the companies whose sector is approximated from the SIC
    code), or "unclassified" for companies without any.
    ``watchlist`` keeps the trades whose issuer or filing ticker states a watched code. The
    size minimums (``SIZE_FILTERS``; 0 is off) apply before the amount minimum."""
    from iirp.analysis.sectors import sector_ids
    from iirp.insider.stats import overview_stats
    from iirp.market.company_size import presets

    at = at or now()
    settings = overview_settings()
    company_limit = company_limit or settings["company_page_rows"]
    factor = settings["candidate_factor"]
    tickers = None
    if watchlist:
        from iirp.watchlist import keys

        tickers = keys(s)
    read = {"index": index, "role": role, "exclude_plans": exclude_plans, "tickers": tickers}
    if days == "today":
        rows = _rows(s, days=1, at=at, accepted=True, **read)
    else:
        # Read-ahead bounds each cold statement by a day's trades; the request's financial
        # rules and full calendar window are unchanged. No statement timeout is relaxed.
        span = chunk_days or days
        rows = []
        for offset in range(0, days, span):
            if checkpoint:
                checkpoint()
            rows.extend(_rows(s, days=min(span, days - offset),
                              at=at.astimezone(ET) - timedelta(days=offset), **read))
    if checkpoint:
        checkpoint()
    # After the index-only read: the sector is the company's, from saved data only.
    classes = company_sectors(s, rows, sic=True)
    if sector != "all":
        wanted = None if sector == "unclassified" else sector
        rows = [row for row in rows if classes[row["issuer_id"]][0] == wanted]
    quotes = _priced(s, rows, settings)
    if checkpoint:
        checkpoint()
    keys = {(row["ticker"], row["transaction_date"].isoformat(), row["issuer_id"])
            for row in rows if row["price"] is None and row["symbol"]}
    # A trade valued from its own price is never above the cap it sets, so the sizes stand.
    sizes = size_checked(s, rows, at=at, settings=settings)
    rows, size_hidden, size_missing = size_filtered(rows, sizes, {
        "min_market_cap": min_market_cap, "min_price": min_price,
        "min_dollar_volume": min_dollar_volume})
    if min_amount > 0:
        rows = [row for row in rows if row["counted"] is not None and row["counted"] >= min_amount]
    buys = [row for row in rows if row["transaction_code"] == "P"]
    sales = [row for row in rows if row["transaction_code"] == "S"]

    def by_amount(side):
        counted = [row for row in side if row["counted"] is not None]
        return sorted(counted, key=lambda row: (row["counted"], row["id"]), reverse=True)

    large_buys, large_sales = by_amount(buys), by_amount(sales)
    executives = sorted(
        (row for row in buys if row["is_ceo"] or row["is_cfo"] or row["is_president"]
         or row["is_chair"]),
        key=lambda row: (row["transaction_date"], row["id"]), reverse=True)
    for row in buys:
        row["holding_change"] = _holding_change(row)
    increases = sorted(
        (row for row in buys if row["holding_change"] is not None and row["holding_change"] >= 20),
        key=lambda row: (row["holding_change"], row["id"]), reverse=True)

    cluster_buys = sorted((company_totals(group) for group in
                           clusters(buys, cluster_days, cluster_people)),
                          key=cluster_sort_key("P"))
    cluster_sales = sorted((company_totals(group) for group in
                            clusters(sales, cluster_days, cluster_people, exclude_cluster_plans)),
                           key=cluster_sort_key("S"))
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["issuer_id"]].append(row)
    companies = sorted((company_totals(group) for group in grouped.values()),
                       key=company_sort_key(company_sort))

    shown = {
        "cluster_buys": cluster_buys[:settings["cluster_rows"]],
        "cluster_sales": cluster_sales[:settings["cluster_rows"]],
        "large_buys": large_buys[:settings["large_rows"]],
        "large_sales": large_sales[:settings["large_rows"]],
        "executive_buys": executives[:settings["executive_rows"]],
        "holding_increases": increases[:settings["holding_rows"]],
        "companies": companies[:company_limit],
    }
    traded = {row["id"]: row for name in ("large_buys", "large_sales", "executive_buys",
                                          "holding_increases") for row in shown[name]}
    owner_views = _owner_views(s, {row["version_id"] for row in traded.values()})
    # Routine or opportunistic (iirp.insider.routine), read for the trades on screen only.
    labels = dict(zip(traded, trade_labels(
        s, [(row["owner_ids"], row["accepted_at"]) for row in traded.values()])))
    if checkpoint:
        checkpoint()

    def trade_view(row):
        owners = owner_views[row["version_id"]]
        return {"id": row["id"], "issuer_id": row["issuer_id"], "name": row["name"],
                "ticker": row["ticker"], "issuer_ticker_raw": row["issuer_ticker_raw"],
                "owners": [owners.get(owner, {"id": owner, "name": owner, "roles": [],
                                              "entity_type": "unknown"})
                           for owner in row["owner_ids"]],
                "date": row["transaction_date"].isoformat(),
                "shares": shares_text(row["trade_shares"]),
                "amount": money_text(row["counted"]),
                "amount_estimated": row["estimated"],
                "holding_change": percent_text(row.get("holding_change")),
                "pattern": labels[row["id"]],
                "price": price_comparison(row["price"], quotes.get(row["symbol"]),
                                          estimated=row["estimated"], low=row["low"],
                                          high=row["high"], check=row["check"]),
                "split": row.get("split")}

    def mismatched(groups):
        return sum(row["mismatch"] for totals in groups for row in totals["rows"])

    # Symbols to quote: every returned row, then unchecked trades that could
    # still enter a ranking (the first candidate_factor × rows of each list).
    wanted = [row["symbol"] for name in ("large_buys", "large_sales", "executive_buys",
                                         "holding_increases") for row in shown[name]]
    wanted += [row["symbol"] for name in ("cluster_buys", "cluster_sales", "companies")
               for totals in shown[name] for row in totals["rows"][:1]]
    candidates = [*large_buys[:factor * settings["large_rows"]],
                  *large_sales[:factor * settings["large_rows"]],
                  *(row for group in (cluster_buys[:factor * settings["cluster_rows"]],
                                      cluster_sales[:factor * settings["cluster_rows"]],
                                      companies[:factor * company_limit])
                    for totals in group for row in totals["rows"])]
    wanted += [row["symbol"] for row in candidates if row["check"]["status"] == "unchecked"]
    quote_symbols = list(dict.fromkeys(symbol for symbol in wanted if symbol))
    quote_symbols = quote_symbols[:settings["max_quote_symbols"]]
    pending = sum(quotes.get(symbol, {}).get("fetched_at") is None for symbol in quote_symbols)

    result = {
        "as_of": at.isoformat(), "indices": index_status(s), "sector": sector, "sectors": sector_ids(),
        "watchlist": watchlist,
        "size_hidden": size_hidden, "size_missing": size_missing, "size_presets": presets(),
        "cluster_buys": _section([company_view(item, quotes) for item in shown["cluster_buys"]],
                                 len(cluster_buys), mismatched(cluster_buys)),
        "cluster_sales": _section([company_view(item, quotes) for item in shown["cluster_sales"]],
                                  len(cluster_sales), mismatched(cluster_sales)),
        "large_buys": _section([trade_view(row) for row in shown["large_buys"]],
                               len(large_buys), sum(row["mismatch"] for row in buys)),
        "large_sales": _section([trade_view(row) for row in shown["large_sales"]],
                                len(large_sales), sum(row["mismatch"] for row in sales)),
        "executive_buys": _section([trade_view(row) for row in shown["executive_buys"]],
                                   len(executives)),
        "holding_increases": _section([trade_view(row) for row in shown["holding_increases"]],
                                      len(increases)),
        "companies": _section([company_view(item, quotes) for item in shown["companies"]],
                              len(companies), sum(row["mismatch"] for row in rows)),
        "company_sort": company_sort, "company_page_rows": settings["company_page_rows"],
        "price_keys": [{"ticker": ticker, "date": day, "issuer_id": issuer}
                       for ticker, day, issuer in sorted(keys)],
        "quote_symbols": quote_symbols, "quotes_pending": pending,
        "price_mismatch_ratio": mismatch_ratio_text(),
        "stats": overview_stats(s, rows, classes, days=days, at=at),
    }
    # The foreign-listing note, read only for the transactions on screen.
    ids = [row["id"] for name in ("large_buys", "large_sales", "executive_buys", "holding_increases")
           for row in shown[name]]
    ids += [row["id"] for name in ("cluster_buys", "cluster_sales", "companies")
            for totals in shown[name] for row in totals["rows"]]
    foreign = foreign_issuers(s, ids)
    for name in shown:
        for item in result[name]["items"]:
            item.update(size_fields(sizes[item["issuer_id"]]))
            for field in ("price", "buy_price", "sell_price"):
                if field in item:
                    item[field]["foreign_listing"] = item["issuer_id"] in foreign
    return result


def size_fields(size):
    return {"market_cap": money_text(size["market_cap"]), "market_cap_basis": size["basis"]
            if size["market_cap"] is not None else None}


def _owner_views(s, versions):
    views = defaultdict(dict)
    if versions:
        for item in s.scalars(select(FilingOwner).where(FilingOwner.version_id.in_(versions))):
            views[item.version_id][item.owner_id] = _owner_view(item.owner_id, item.relationship)
    return views
