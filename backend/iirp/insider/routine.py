"""Routine and opportunistic open-market traders, after Cohen, Malloy and Pomorski (2012),
"Decoding Inside Information", Journal of Finance 67(3).

A filer is labelled for one calendar year Y from their open-market purchases and sales
(``TRADE_ROWS``; both sides together) in the three calendar years before Y, each placed in
the US Eastern month SEC accepted its filing:
- with at least one such trade in each of the three years, the filer is "routine" in Y when
  one calendar month has trades in all three years, and "opportunistic" otherwise;
- with a year lacking trades, there is no label.
A row takes the year of its own acceptance. Labels describe a filing habit, not a signal;
they are computed when a page reads its rows and never stored. The saved Form 4 trades
start in 2021, so the first labels are for 2024; earlier saved years label earlier ones.
"""

from collections import defaultdict
from datetime import datetime
from itertools import batched

from sqlalchemy import extract, func, select

from iirp.analysis.calendar import ET
from iirp.models import Filing, TradeOwner

YEARS = 3
# Filers read by one statement. Cold, a filer's range is two or three random index pages
# (about 7 ms each on the shared disk): 92 filers took 1.6 s, so 40 stay near 0.7 s.
FILERS = 40


def _year(accepted_at):
    if isinstance(accepted_at, str):
        accepted_at = datetime.fromisoformat(accepted_at)
    return accepted_at.astimezone(ET).year if accepted_at else None


def owner_labels(s, wanted):
    """{(owner CIK, year): "routine" | "opportunistic"} for the pairs in ``wanted`` that can
    be labelled. Each filer's acceptance range over the years read, from
    ``ix_trade_owner_trades`` or ``ix_trade_owner_filings`` (which holds every column read here,
    one entry per filing), hidden filings left out through ``ix_filing_hidden``; ``FILERS``
    filers a statement: a few index pages each, so a cold statement stays under a second."""
    wanted = set(wanted)
    if not wanted:
        return {}
    years = {year for _, year in wanted}
    owner = TradeOwner
    local = func.timezone("America/New_York", owner.accepted_at)
    hidden = select(Filing.accession).where(Filing.accession == owner.accession,
                                            Filing.visible.isnot(True))
    months = defaultdict(set)
    for ciks in batched(sorted({cik for cik, _ in wanted}), FILERS):
        statement = select(owner.owner_id, extract("year", local), extract("month", local)).where(
            owner.owner_id.in_(ciks),
            owner.accepted_at >= datetime(min(years) - YEARS, 1, 1, tzinfo=ET),
            owner.accepted_at < datetime(max(years), 1, 1, tzinfo=ET),
            ~hidden.exists(),
        ).distinct()
        for cik, year, month in s.execute(statement):
            months[cik, int(year)].add(int(month))
    labels = {}
    for cik, year in wanted:
        before = [months[cik, year - back] for back in range(1, YEARS + 1)]
        if all(before):
            labels[cik, year] = "routine" if set.intersection(*before) else "opportunistic"
    return labels


def trade_labels(s, trades):
    """The label of each (filer CIKs, acceptance time) pair, in order: "routine" when one of
    its filers is routine that year, else "opportunistic" when one is labelled, else None."""
    keyed = [(list(owners), _year(accepted_at)) for owners, accepted_at in trades]
    labels = owner_labels(s, {(cik, year) for owners, year in keyed if year for cik in owners})
    shown = []
    for owners, year in keyed:
        found = {labels.get((cik, year)) for cik in owners}
        shown.append("routine" if "routine" in found
                     else "opportunistic" if "opportunistic" in found else None)
    return shown
