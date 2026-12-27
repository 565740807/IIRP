"""Six months (or another span) of one company's open-market Insider trades, in figures.

The rows are the overview's (``iirp.insider.overview._rows``): open-market purchases
and sales (P/S) of the non-derivative table, current and visible, in US dollars,
dated by the trade from the same calendar day ``months`` back through today (US
Eastern) and never after their own acceptance day. The company page's headline counts
the same rows for the range except that it also counts trades in other currencies;
no saved filing states a currency other than US dollars, so the counts agree.

Amounts are the effective price (filed, else estimated from the trade day's bar) times
the shares; a trade whose price fails the check (``iirp.insider.prices``) or that is worth
more than its company (``overview.size_checked``) counts as a trade but is left out of every
amount and average, and is reported on its own. The headline applies the same checks but
uses only filed prices, without estimates.

A predecessor issuer's trades before it was replaced count as the company's
(``iirp.market.predecessors``); their filings name the predecessor. Filings are merged
here, not in the browser: one line per filing with its first and
last trade day, each side's shares, counted amount and share-weighted average price.
Everything is read from the local database.
"""

from collections import defaultdict
from decimal import Decimal

from dateutil.relativedelta import relativedelta

from iirp.analysis.calendar import ET
from iirp.insider.activity import _largest, _side, _trader_views
from iirp.insider.common import _cik
from iirp.insider.overview import _average, _rows, _sum, priced
from iirp.insider.prices import percent_text, price_text, shares_text
from iirp.models import now

FILINGS = 10
SIDES = (("S", "sell"), ("P", "buy"))


def _order(row):
    return row["transaction_date"], row["accepted_at"], row["id"]


def _newest(rows):
    return max(map(_order, rows))


def _plan_share(rows):
    """Percent of the counted amount traded under a 10b5-1 plan; None without any."""
    total = _sum(rows)
    if not total:
        return None
    return percent_text((_sum([row for row in rows if row["is_plan"]]) or 0) / total * 100)


def _notes(rows):
    """Whether a counted amount was estimated, and the trades left out without a price."""
    return {"estimated": any(row["estimated"] for row in rows if row["counted"] is not None),
            "missing_price_rows": sum(row["amount"] is None for row in rows)}


def _split_note(rows):
    """The side's splits since its trades (``iirp.insider.splits``) and, when every trade has
    the same factor, its filed shares and filed average price; None without a split."""
    notes = [row.get("split") for row in rows]
    first = next((note for note in notes if note), None)
    if first is None:
        return None
    note = {**first, "reported_price": None, "reported_shares": None,
            "reported_shares_after": None}
    if any((other or {}).get("factor") != first["factor"] for other in notes):
        return note
    factor = Decimal(first["factor"])
    shares = [row["trade_shares"] for row in rows if row["trade_shares"] is not None]
    known = [row for row in rows if row["counted"] is not None and row["trade_shares"]]
    filed = sum((row["trade_shares"] for row in known), Decimal(0)) / factor
    return {**note, "reported_shares": shares_text(sum(shares) / factor) if shares else None,
            "reported_price": price_text(_sum(known) / filed) if filed else None}


def _filing_side(side, rows):
    shares = [row["trade_shares"] for row in rows if row["trade_shares"] is not None]
    return {"side": side, "trades": len(rows), "plan": any(row["is_plan"] for row in rows),
            "shares": shares_text(sum(shares)) if shares else None,
            "amount": _side(rows)["amount"], "average": _average(rows, None)["price"],
            "split": _split_note(rows), **_notes(rows)}


def _filing(rows, view, issuer_id):
    """One filing: its days, filers (named as in the filing), each side it trades and,
    for a predecessor's filing, the issuer that filed it."""
    latest = max(rows, key=_order)
    sides = [_filing_side(side, [row for row in rows if row["transaction_code"] == code])
             for code, side in SIDES if any(row["transaction_code"] == code for row in rows)]
    predecessor = latest["issuer_id"] != issuer_id
    return {"accession": latest["accession"], "transaction_id": latest["id"],
            "predecessor": predecessor,
            "issuer_id": latest["issuer_id"] if predecessor else None,
            "issuer_name": latest["name"] if predecessor else None,
            "start_date": min(row["transaction_date"] for row in rows).isoformat(),
            "end_date": latest["transaction_date"].isoformat(),
            "owners": [view(owner, rows[0]["transaction_code"], rows)
                       for owner in rows[0]["owner_ids"]],
            "sides": sides}


def insider_summary(s, issuer_id, *, months=6, at=None):
    at = at or now()
    issuer_id = _cik(issuer_id)
    end = at.astimezone(ET).date()
    start = end - relativedelta(months=months)
    rows = _rows(s, days=(end - start).days + 1, at=at, issuer=issuer_id)
    priced(s, rows, at=at)
    sales = [row for row in rows if row["transaction_code"] == "S"]
    buys = [row for row in rows if row["transaction_code"] == "P"]
    filings = defaultdict(list)
    for row in rows:
        filings[row["accession"]].append(row)
    recent = sorted(filings.values(), key=_newest, reverse=True)[:FILINGS]
    seller = _largest(sales)[0][:1]
    # A filing's rows all name the same filers.
    filers = [((owner, trades[0]["transaction_code"]), trades)
              for trades in recent for owner in trades[0]["owner_ids"]]
    view = _trader_views(s, seller + filers)
    return {"issuer_id": issuer_id, "months": months, "as_of": at.isoformat(),
            "start_date": start.isoformat(), "end_date": end.isoformat(),
            "trades": len(rows), "sell": {**_side(sales), **_notes(sales)},
            "buy": {**_side(buys), **_notes(buys)},
            "trade_days": len({row["transaction_date"] for row in rows}),
            "last_date": max(row["transaction_date"] for row in rows).isoformat() if rows else None,
            "plan_share": _plan_share(rows),
            "amount_estimated": any(row["estimated"] for row in rows if row["counted"] is not None),
            "missing_price_rows": sum(row["amount"] is None for row in rows),
            "price_mismatch_rows": sum(row["mismatch"] for row in rows),
            "top_seller": view(*seller[0][0], seller[0][1]) if seller else None,
            "filing_count": len(filings),
            "filings": [_filing(trades, view, issuer_id) for trades in recent]}
