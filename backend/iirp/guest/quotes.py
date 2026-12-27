"""Which saved stock quotes a guest reads (``iirp.market.stock_quotes.shown_quotes``).

The owner's pages keep the quotes of what the owner looks at fresh (the watchlist, a company
page), so a code's intraday quote and its fetch time would tell a guest what the owner watches.
A guest reads the saved quote of a public code, refreshed whoever looks: a home-strip
instrument, a sector, industry-group or benchmark fund, an index member. Of the guest's own
codes (their watchlist, the codes their reads asked quotes for: their ``quotes`` requests,
``iirp.guest.requests.ask_quotes``) a guest reads only a quote fetched since the code became
theirs, which their request fetches again when it is older (``requests._quotes``): what they see
follows their own asking, never the owner's refreshing. Any other code reads as not quoted yet,
so its page shows the last close; an anonymous guest has no codes of their own.
"""
from sqlalchemy import func, select

from iirp.guest import REQUEST, sandbox
from iirp.models import GuestRequest, IndexConstituent


def public(s, symbols) -> set:
    """The codes among ``symbols`` (Yahoo form, BRK-B) whose quotes are anyone's."""
    from iirp.market.long_prices import funds
    from iirp.market.yahoo import MARKETS

    found = {symbol for symbol in symbols if symbol in MARKETS} | (set(symbols) & funds())
    rest = set(symbols) - found
    if rest:
        member = func.upper(func.replace(IndexConstituent.ticker, ".", "-"))
        found |= set(s.scalars(select(member).where(member.in_(sorted(rest))).distinct()))
    return found


def own(s, symbols) -> dict:
    """Of ``symbols``, the current guest's codes, each with when it became theirs: added to their
    watchlist, or first asked for by their reads."""
    from iirp.watchlist import scope

    asked = REQUEST.get()
    found = sandbox(s) if asked is None else None
    sandbox_id = asked["sandbox"] if asked is not None else found.id if found else None
    if sandbox_id is None or not symbols:
        return {}
    since = {}
    item = scope(s).model
    for code, added in s.execute(scope(s).rows(item.ticker, item.added_at)
                                 .where(item.ticker.in_(sorted(symbols)))):
        since[code] = added
    for made, payload in s.execute(select(GuestRequest.created_at, GuestRequest.payload).where(
            GuestRequest.sandbox_id == sandbox_id, GuestRequest.kind == "quotes")):
        for code in (payload.get("body") or {}).get("symbols", []):
            code = str(code).upper()
            if code in symbols and (code not in since or made < since[code]):
                since[code] = made
    return since


def visible(s, fetched) -> set:
    """The codes of ``fetched`` (code → when its saved quote was fetched) whose saved quotes the
    current guest reads."""
    found = public(s, fetched)
    rest = set(fetched) - found
    mine = own(s, rest) if rest else {}
    return found | {code for code, since in mine.items() if fetched[code] >= since}
