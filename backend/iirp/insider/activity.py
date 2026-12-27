"""Open-market Insider activity per stock code, for small marks beside a code.

The rules are the overview's (``iirp.insider.overview``): open-market purchases
and sales (P/S) of the non-derivative table in US dollars, from visible filings,
dated by the trade over the last ``days`` calendar days ending today (US Eastern),
and never dated after their own acceptance day. Amounts are the effective price
times the shares; a trade with a suspect price, or worth more than its company
(``overview.size_checked``), is counted as a trade but left out of the amounts, as
in the overview. 10b5-1 plan trades count like any other and
are also reported on their own.

A trade belongs to a requested code when its issuer's ticker or the ticker its
filing states names that code (any class of a multi-class text), or SEC's codes for the
issuer do beside a text that is not one plain code ("(SIRI)"); "." and "-" are the same. Everything is read from the local database: no quote, price or
identity request is made for these marks.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select, text

from iirp.analysis.calendar import ET
from iirp.insider.overview import (
    _owner_views,
    _people,
    _rows,
    _sum,
    company_codes,
    company_sectors,
    company_totals,
    priced,
)
from iirp.insider.prices import money_text
from iirp.insider.tickers import corrected
from iirp.market.classification import SIC
from iirp.models import Owner, now
from iirp.models.insider import REGROUPED_ROWS

MAX_TICKERS = 200
TOP_TRADERS = 3


def ticker_key(value):
    """The form codes are compared in: upper case, "." read as "-"."""
    return (value or "").strip().upper().replace(".", "-")


def _side(rows):
    return {"people": _people(rows), "trades": len(rows), "amount": money_text(_sum(rows))}


def _largest(rows):
    """Each owner's trades on each side, largest counted amount first (unknown last): the
    first TOP_TRADERS of them, and how many owner-side pairs there are."""
    grouped = defaultdict(list)
    for row in rows:
        for owner in row["owner_ids"]:
            grouped[(owner, row["transaction_code"])].append(row)
    ordered = sorted(grouped.items(), key=lambda item: (
        _sum(item[1]) is None, -(_sum(item[1]) or 0),
        -max(row["transaction_date"] for row in item[1]).toordinal(), item[0]))
    return ordered[:TOP_TRADERS], len(grouped)


def _trader_views(s, shown):
    """Names and roles of every shown trader, read once for all codes: the name as filed,
    else the saved owner's name."""
    views = _owner_views(s, {row["version_id"] for _, trades in shown for row in trades})
    owners = {owner for (owner, _), _ in shown}
    names = dict(s.execute(select(Owner.id, Owner.name).where(Owner.id.in_(owners))).all()) if owners else {}

    def view(owner, code, trades):
        latest = max(trades, key=lambda row: (row["transaction_date"], row["id"]))
        filed = views[latest["version_id"]].get(owner, {"id": owner, "name": owner, "roles": []})
        return {"id": owner, "name": filed["name"] if filed["name"] != owner else names.get(owner) or owner,
                "roles": filed["roles"], "side": "buy" if code == "P" else "sell", "trades": len(trades),
                "amount": money_text(_sum(trades)), "last_date": latest["transaction_date"].isoformat()}
    return view


def _summary(rows, traders):
    buys = [row for row in rows if row["transaction_code"] == "P"]
    sales = [row for row in rows if row["transaction_code"] == "S"]
    buy, sell = _sum(buys), _sum(sales)
    # As in the overview: an absent side is zero, a side without any counted amount is unknown.
    known = (not buys or buy is not None) and (not sales or sell is not None)
    net = (buy or Decimal(0)) - (sell or Decimal(0)) if known else None
    latest = max(rows, key=lambda row: (row["transaction_date"], row["id"]))
    shown, count = traders
    return {"issuer_id": latest["issuer_id"], "name": latest["name"], "ticker": latest["ticker"],
            "buy": _side(buys), "sell": _side(sales), "net_amount": money_text(net),
            "last_date": latest["transaction_date"].isoformat(),
            "plan_trades": sum(bool(row["is_plan"]) for row in rows),
            "amount_estimated": any(row["estimated"] for row in rows if row["counted"] is not None),
            "missing_price_rows": sum(row["amount"] is None for row in rows),
            "price_mismatch_rows": sum(row["mismatch"] for row in rows),
            "traders": shown, "trader_count": count}


def activity(s, tickers, *, days=30, at=None):
    """Activity of each requested code that has any; codes without trades are left out."""
    at = at or now()
    keys = sorted({key for key in map(ticker_key, tickers) if key})
    end = at.astimezone(ET).date()
    rows = _rows(s, days=days, at=at, tickers=keys) if keys else []
    priced(s, rows, at=at)
    wanted = set(keys)
    grouped = defaultdict(list)
    for row in rows:
        for key in row["codes"] & wanted:
            grouped[key].append(row)
    largest = {key: _largest(grouped[key]) for key in keys if grouped[key]}
    view = _trader_views(s, [pair for shown, _ in largest.values() for pair in shown])
    items = {key: _summary(grouped[key], ([view(owner, code, trades) for (owner, code), trades in shown], count))
             for key, (shown, count) in largest.items()}
    return {"as_of": at.isoformat(), "days": days,
            "start_date": (end - timedelta(days=days - 1)).isoformat(), "end_date": end.isoformat(),
            "items": items}


def _totals(rows):
    """Amounts of a set of companies' trades, with the overview's unknown-side rule."""
    issuers = {row["issuer_id"] for row in rows}
    if not rows:
        return {"companies": 0, "buy_companies": 0, "sell_companies": 0, "buy_amount": None,
                "sell_amount": None, "net_amount": None, "amount_estimated": False,
                "missing_price_rows": 0, "price_mismatch_rows": 0}
    totals = company_totals(rows)
    return {"companies": len(issuers),
            "buy_companies": len({row["issuer_id"] for row in totals["buys"]}),
            "sell_companies": len({row["issuer_id"] for row in totals["sales"]}),
            "buy_amount": money_text(totals["buy"]), "sell_amount": money_text(totals["sell"]),
            "net_amount": money_text(totals["net"]),
            "amount_estimated": any(row["estimated"] for row in rows if row["counted"] is not None),
            "missing_price_rows": sum(row["amount"] is None for row in rows),
            "price_mismatch_rows": sum(row["mismatch"] for row in rows)}


def sector_activity(s, *, days=30, at=None):
    """Open-market purchases and sales of the last ``days`` days by each company's
    current sector and industry group, by the overview's rule (``company_sectors`` with the
    sector approximated from the SIC code for a company that has no other), so a sector's
    totals are those of the overview's statistics.

    Companies without any sector are reported as unclassified; industry groups count only
    companies with a GICS sub-industry. Each sector says how many of its companies have none,
    and how many of those are placed by their SIC code.
    """
    from iirp.analysis.sectors import industry_groups, sector_ids

    at = at or now()
    end = at.astimezone(ET).date()
    rows = _rows(s, days=days, at=at)
    priced(s, rows, at=at)
    classes = company_sectors(s, rows, sic=True)
    by_sector, by_group, unclassified = defaultdict(list), defaultdict(list), []
    for row in rows:
        sector, group = classes[row["issuer_id"]]
        if sector is None:
            unclassified.append(row)
            continue
        by_sector[sector].append(row)
        if group and group != SIC:
            by_group[group].append(row)
    ungrouped, approximated = Counter(), Counter()
    for sector, group in classes.values():
        if sector and group in (None, SIC):
            ungrouped[sector] += 1
            approximated[sector] += group == SIC
    return {"as_of": at.isoformat(), "days": days,
            "start_date": (end - timedelta(days=days - 1)).isoformat(), "end_date": end.isoformat(),
            "companies": len(classes),
            "sectors": [{"id": sector, **_totals(by_sector[sector]),
                         "ungrouped": ungrouped[sector], "sic_companies": approximated[sector]}
                        for sector in sector_ids()],
            "groups": [{"id": group["id"], "sector": group["sector"], **_totals(by_group[group["id"]])}
                       for group in industry_groups()],
            "unclassified": _totals(unclassified)}


NEWS_DAYS = 30
NEWS_TRADERS = 5


def _news_lines(trades, owner):
    """One line per insider and side: the trades of the same filing owners on the same side,
    their counted amount (the overview's rule: rows with a suspect or missing price are left out),
    how many there are and their trade days. Largest amount first; lines without any counted
    amount last. Each line opens its newest trade."""
    grouped = defaultdict(list)
    for row in trades:
        grouped[(tuple(row["owner_ids"]), row["transaction_code"])].append(row)
    lines = []
    for (owners, code), rows in grouped.items():
        counted = [row["counted"] for row in rows if row["counted"] is not None]
        total = sum(counted, Decimal(0)) if counted else None
        newest = max(rows, key=lambda row: (row["transaction_date"], row["first_accepted_at"], row["id"]))
        days = sorted(row["transaction_date"] for row in rows)
        lines.append((total, newest, {
            "id": newest["id"], "side": "buy" if code == "P" else "sell",
            "owners": [owner(newest, identifier) for identifier in owners],
            "amount": money_text(total), "amount_partial": total is not None and len(counted) < len(rows),
            "amount_estimated": any(row["estimated"] for row in rows if row["counted"] is not None),
            "price_mismatch": any(row["mismatch"] for row in rows), "trades": len(rows),
            "first_date": days[0].isoformat(), "last_date": days[-1].isoformat(),
            "accepted_at": max(row["first_accepted_at"] for row in rows).isoformat()}))
    lines.sort(key=lambda line: (line[0] is None, -(line[0] or 0), -line[1]["transaction_date"].toordinal(),
                                 line[2]["owners"][0]["name"] if line[2]["owners"] else "", line[2]["id"]))
    return [line for _, _, line in lines]


def _counted(trades, code):
    """The counted amount of one side's trades (the overview's rule); None when none counts."""
    counted = [row["counted"] for row in trades
               if row["transaction_code"] == code and row["counted"] is not None]
    return money_text(sum(counted, Decimal(0))) if counted else None


def _originals(issuers):
    """(id, original acceptance) of the corrected rows of ``issuers``. Only corrected rows
    carry one, and ix_event_issuer_regrouped holds just those, so only they are read from
    the wide table, not every candidate by id. ``REGROUPED_ROWS`` is literal SQL so that a
    prepared statement's generic plan can use the partial index."""
    from iirp.models import TransactionEvent

    event = TransactionEvent
    return select(event.id, event.data["original_accepted_at"].astext).where(
        event.issuer_id.in_(sorted(issuers)), text(REGROUPED_ROWS))


def new_trade_rows(s, since, at, skip=frozenset()):
    """Unpriced facts for the board: candidates and original acceptance, without quotes."""
    from iirp.insider.overview import filing_visible, names_any, overview_rows_clause
    from iirp.models import Issuer, TransactionEvent

    keys = sorted(since)
    if not keys:
        return []
    floor = max(min(since.values()), at - timedelta(days=NEWS_DAYS))
    event = TransactionEvent
    # Every column and condition is covered by ix_event_overview, so the candidates come
    # from that index alone.
    statement = select(
        event.id, event.issuer_id, event.version_id, event.transaction_date, event.accepted_at,
        event.transaction_code, event.trade_shares, event.reported_price, event.is_plan, event.owner_ids,
        event.price_range_low, event.price_range_high, Issuer.name, Issuer.ticker.label("issuer_ticker"),
        Issuer.sec_tickers, event.filing_ticker, event.accession,
    ).join(Issuer, Issuer.id == event.issuer_id).where(
        overview_rows_clause(), filing_visible(event.accession), event.accepted_at > floor,
        event.accepted_at <= at,
        event.transaction_date <= func.date(func.timezone("America/New_York", event.accepted_at)),
        names_any(keys, event.filing_ticker),
    )
    rows = [dict(row) for row in s.execute(statement).mappings() if row["accession"] not in skip]
    originals = dict(s.execute(_originals({row["issuer_id"] for row in rows})).all()) if rows else {}
    for row in rows:
        original = originals.get(row["id"])
        first = datetime.fromisoformat(original) if original else row["accepted_at"]
        if first.tzinfo is None:
            first = first.replace(tzinfo=timezone.utc)
        row["first_accepted_at"] = first
    return rows


def new_trades(s, since, *, at=None, skip=frozenset(), rows=None, traders=True):
    """New open-market purchases and sales after each code's start, within NEWS_DAYS.

    Corrections carry their original acceptance. Optional unpriced ``rows`` come from
    the board snapshot; prices, checks and totals are still computed with today's quote.
    Without ``traders`` (the watchlist's marks) the items leave out ``traders`` and
    ``trader_count``, and the filers' names are not read.
    """
    at = at or now()
    keys = sorted(since)
    rows = new_trade_rows(s, since, at, skip) if rows is None else rows
    grouped = defaultdict(list)
    for row in rows:
        first = row["first_accepted_at"]
        recent = at - timedelta(days=NEWS_DAYS) < row["accepted_at"] <= at
        if row["accession"] in skip or not recent:
            continue
        # Rows of a snapshot saved before SEC's codes were read with them have none.
        sec = row.get("sec_tickers")
        for key in company_codes(row["issuer_ticker"], sec, row["filing_ticker"]) & set(keys):
            if since[key] < first <= at:
                grouped[key].append(
                    {**row, "issuer_ticker": corrected(row["issuer_ticker"], sec)})
    shown = [row for trades in grouped.values() for row in trades]
    priced(s, shown, at=at)
    views, names = {}, {}
    if traders:
        views = _owner_views(s, {row["version_id"] for row in shown})
        owners = {owner for row in shown for owner in row["owner_ids"]}
        names = dict(s.execute(select(Owner.id, Owner.name).where(Owner.id.in_(owners))).all()) if owners else {}

    def owner(row, identifier):
        filed = views[row["version_id"]].get(identifier)
        return {"id": identifier, "name": filed["name"] if filed and filed["name"] != identifier
                else names.get(identifier) or identifier}

    result = []
    for key, trades in grouped.items():
        trades.sort(key=lambda row: (row["first_accepted_at"], row["transaction_date"], row["id"]), reverse=True)
        latest = trades[0]
        item = {
            "ticker": key, "issuer_id": latest["issuer_id"], "name": latest["name"],
            "since": since[key].isoformat(), "latest_at": latest["first_accepted_at"].isoformat(),
            "trades": len(trades), "buys": sum(row["transaction_code"] == "P" for row in trades),
            "sales": sum(row["transaction_code"] == "S" for row in trades),
            # The watchlist's marks: how many filings and each side's counted amount.
            "filings": len({row["accession"] for row in trades}),
            "amounts": {side: _counted(trades, code)
                        for side, code in (("buy", "P"), ("sell", "S"))},
        }
        if traders:
            lines = _news_lines(trades, owner)
            item.update(traders=lines[:NEWS_TRADERS], trader_count=len(lines))
        result.append(item)
    result.sort(key=lambda item: (item["latest_at"], item["ticker"]), reverse=True)
    return result
