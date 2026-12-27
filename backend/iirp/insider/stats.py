"""Totals of the Insider overview's trades, from the very rows its lists show.

Each side (P purchases, S sales) gives its counted amount, its trades, the distinct
filers and companies, and the part traded under 10b5-1 plans. A trade with a suspect
price counts as a trade but not in any amount (``iirp.insider.overview``). Shares of a
sector or industry group are percents of the side's counted amount; groups count only
companies with a GICS sub-industry, the rest of a sector's companies are "ungrouped", except
those whose sector is approximated from the SIC code (group "sic"; ``sic_companies`` of the
sector counts them). Companies without a sector come last whatever their amount.
"""

from collections import defaultdict
from datetime import timedelta

from sqlalchemy import func, select, text

from iirp.analysis.calendar import ET
from iirp.insider.overview import _people, _sum, company_totals
from iirp.insider.prices import money_text, percent_text
from iirp.market.classification import SIC
from iirp.models import TransactionEvent
from iirp.models.insider import TRADE_ROWS

UNCLASSIFIED = "unclassified"
UNGROUPED = "ungrouped"


def _side(rows):
    plans = [row for row in rows if row["is_plan"]]
    return {"amount": money_text(_sum(rows)), "trades": len(rows), "people": _people(rows),
            "companies": len({row["issuer_id"] for row in rows}),
            "plan_amount": money_text(_sum(plans)), "plan_trades": len(plans),
            "amount_estimated": any(row["estimated"] for row in rows if row["counted"] is not None),
            "price_mismatch_rows": sum(row["mismatch"] for row in rows)}


def _share(part, whole):
    return percent_text(part / whole * 100) if part is not None and whole else None


def _parts(parts, totals):
    """Each part's (``fields``, rows) amounts and shares, the largest gross amount first;
    parts without trades last, in the given order; unclassified after all of them."""
    items = []
    for fields, rows in parts:
        if callable(fields):
            fields = fields(rows)
        buy = _sum([row for row in rows if row["transaction_code"] == "P"])
        sell = _sum([row for row in rows if row["transaction_code"] == "S"])
        items.append(((buy or 0) + (sell or 0), {
            **fields, "companies": len({row["issuer_id"] for row in rows}),
            "buy_amount": money_text(buy), "sell_amount": money_text(sell),
            "buy_share": _share(buy, totals["buy"]), "sell_share": _share(sell, totals["sell"])}))
    items.sort(key=lambda item: (item[1]["id"] == UNCLASSIFIED, -item[0]))
    return [item for _, item in items]


def _sector_fields(sector, classes):
    def fields(rows):
        approximated = {row["issuer_id"] for row in rows if classes[row["issuer_id"]][1] == SIC}
        return {"id": sector, "sic_companies": len(approximated)}
    return fields


def latest_filing_day(s, at):
    """The US Eastern day of the newest accepted purchase or sale up to ``at``, read
    backwards along ix_event_accepted_trades."""
    event = TransactionEvent
    newest = s.scalar(select(func.max(event.accepted_at)).where(
        text(TRADE_ROWS), event.accepted_at <= at))
    return newest.astimezone(ET).date().isoformat() if newest else None


def overview_stats(s, rows, classes, *, days, at):
    """``classes`` maps each issuer to its (sector, industry group), as
    ``company_sectors`` gives them."""
    from iirp.analysis.sectors import sector_ids

    end = at.astimezone(ET).date()
    accepted = days == "today"
    totals = company_totals(rows) if rows else {"buys": [], "sales": [], "buy": None,
                                                "sell": None, "net": None}
    sectors = {sector: [] for sector in (*sector_ids(), UNCLASSIFIED)}
    groups = defaultdict(list)
    for row in rows:
        sector, group = classes[row["issuer_id"]]
        sectors.setdefault(sector or UNCLASSIFIED, []).append(row)
        if sector:
            groups[(sector, group or UNGROUPED)].append(row)
    return {
        "basis": "accepted" if accepted else "trade_date",
        "start_date": (end if accepted else end - timedelta(days=days - 1)).isoformat(),
        "end_date": end.isoformat(),
        # Only for today's filings: the last day any purchase or sale was filed.
        "latest_filing_day": latest_filing_day(s, at) if accepted else None,
        "buy": _side(totals["buys"]), "sell": _side(totals["sales"]),
        "net_amount": money_text(totals["net"]),
        "sectors": _parts([(_sector_fields(sector, classes), items)
                           for sector, items in sectors.items()], totals),
        "groups": _parts([({"id": group, "sector": sector}, items)
                          for (sector, group), items in groups.items()], totals),
    }
