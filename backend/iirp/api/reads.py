"""Read projections from committed local facts; none of these reads fetch a source."""

from sqlalchemy import or_, select

from iirp.config import refresh
from iirp.db import session
from iirp.jobs.providers import sec_configured
from iirp.market.yahoo import MARKETS, source_contract
from iirp.messages import UserError, msg
from iirp.models import Issuer, Owner, Security, now


def home():
    """Saved quotes of the strip instruments shown now; the browser asks /freshness/ensure for new ones."""
    from iirp.display import strip_selection
    from iirp.market.instruments import shown_symbols
    from iirp.market.reads import quote_views
    from iirp.models import MarketQuote

    current = now()
    with session() as s:
        selected = strip_selection(s)
        saved = {row.symbol: row.data for row in s.scalars(select(MarketQuote).where(MarketQuote.symbol.in_(selected)))}
        shown = shown_symbols(selected, saved, current)
        market = quote_views(s, {symbol: MARKETS[symbol] for symbol in shown}, current, trend=40)
    browser = refresh()["browser"]
    return {"observed_at": current, "market": market, "refresh": browser}


def feed(session_id="", cursor="", kind="all", order="transaction", index="all", watchlist=False):
    from iirp.insider.feed import feed as read_feed
    from iirp.insider.feed import reading_sessions
    from iirp.insider.feed_updates import pending_feed_metadata
    from iirp.market.classification import Memberships

    with session() as s, s.begin():
        reading_sessions(s)
        result = read_feed(s, session_id, cursor, kind, order, index, watchlist)
        # Index marks are read now, not from the group revision, so they follow the weekly lists.
        Memberships(s).mark(result["groups"])
        # Polling has its own scalar endpoint; ordinary page reads do not repeat
        # the full latest-revision scan just to report an update count.
        result["new_count"] = 0
        if not cursor:
            # Later pages only append groups; the summary comes with the first
            # page and with every update check.
            result["pending_summary"], result["pending_filings"] = pending_feed_metadata(s, preview=True)
        return result


def search(q):
    """Saved stocks, companies and people by code, name or alias, best first: a stock named by
    exactly this alias, the company or stock of exactly this code ("." read as "-"), other
    aliases, then codes and names beginning with the query before those only holding it."""
    from iirp.aliases import code_key, fold
    from iirp.insider.lookup import begins, issuer_by_code, issuer_order

    q = q.strip()
    if not q:
        return {
            "items": [],
            "data": {"message": msg("search.hint")},
        }
    if len(q) > 100:
        raise UserError("search.too_long", max=100)
    code = code_key(q)
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    term = "%" + escaped + "%"
    with session() as s:
        aliases = alias_items(s, q)
        exact = [item for item in aliases if fold(item["alias"]) == fold(q)]
        items = exact + [item for item in _code_items(s, code, issuer_by_code(q)[0])
                         if not _found(exact, item)]
        items += [item for item in aliases if item not in exact and not _found(items, item)]
        for security in s.scalars(
            select(Security)
            .where(Security.symbol.ilike(term) | Security.name.ilike(term))
            .order_by(Security.symbol.ilike(escaped + "%").desc(),
                      begins(Security.name, q).desc(), Security.symbol)
            .limit(20)
        ):
            item = _security_item(security)
            if not _found(items, item):
                items.append(item)
        named = select(Issuer).where(or_(Issuer.name.ilike(term), Issuer.id.ilike(term),
                                         *issuer_by_code(q))).order_by(*issuer_order(q))
        people = select(Owner).where(Owner.name.ilike(term) | Owner.id.ilike(term)).order_by(
            begins(Owner.name, q).desc(), Owner.name)
        for query, kind in ((named, "company"), (people, "person")):
            for entity in s.scalars(query.limit(20)):
                if any(x["kind"] == kind and x["id"] == entity.id for x in items):
                    continue
                items.append(
                    {
                        "id": entity.id,
                        "kind": kind,
                        "name": entity.name,
                        "href": ("/companies/" if kind == "company" else "/people/") + entity.id,
                    }
                )

        _detail_links(s, items)
        return {
            "items": items,
            "data": {"message": msg("search.scope")},
        }


def _security_item(security, issuer_id=None):
    issuer_id = security.issuer_id or issuer_id
    return {
        "id": issuer_id or security.id,
        "kind": "company" if issuer_id else "security",
        "name": security.name or security.symbol,
        "ticker": security.symbol,
        "security_id": security.id,
        "issuer_id": issuer_id,
        "href": "/companies/" + issuer_id if issuer_id
        else "/analysis/monthly?tickers=" + security.symbol,
    }


def _found(items, item):
    """Whether these items hold the same company, security or code already."""
    return any(x["id"] in (item["id"], item.get("security_id"))
               or item["ticker"] in x["ticker"].split(", ") for x in items)


def _code_items(s, code, listed):
    """The stock of exactly this code: its saved security, with the company SEC lists the code
    for when the security names none, or that company alone without a saved security."""
    issuer = s.scalar(select(Issuer).where(listed).order_by(Issuer.id.desc()).limit(1))
    security = s.scalar(select(Security).where(Security.symbol == code)
                        .order_by(Security.id).limit(1))
    if security is not None:
        return [_security_item(security, issuer and issuer.id)]
    if issuer is None:
        return []
    return [{"id": issuer.id, "kind": "company", "name": issuer.name, "ticker": code,
             "security_id": None, "issuer_id": issuer.id, "href": "/companies/" + issuer.id}]


def _detail_links(s, items):
    """A code without a company opens its market detail page when that page shows it (a strip
    instrument, a watched code or one kept in the long-term daily prices), else its monthly
    analysis."""
    from urllib.parse import quote

    from iirp.market.reads import kept_codes
    from iirp.watchlist import parse_ticker

    codes = [item["ticker"] for item in items if item["kind"] == "security"]
    kept = kept_codes(s, codes)
    for item in items:
        if item["kind"] != "security":
            continue
        if item["ticker"] in MARKETS:
            item["href"] = "/market/" + quote(item["ticker"], safe="")
        elif parse_ticker(item["ticker"]) in kept:
            item["href"] = "/market/" + parse_ticker(item["ticker"])


def alias_items(s, q):
    """Stocks the term names through config/aliases.toml ("Google" → GOOGL, GOOG), first in the results.

    A code's company is its security's issuer, else the issuer the index lists
    name for it; share classes of one company make one item. A code without a
    saved security or issuer opens its market detail page or monthly analysis
    (``_detail_links``).
    """
    from iirp.aliases import code_key, matches
    from iirp.models import IndexConstituent

    items: list[dict] = []
    for alias, codes in matches(q):
        securities = {row.symbol: row for row in s.scalars(select(Security).where(Security.symbol.in_(codes)))}
        # The S&P 500 list's CIK first: the lists can disagree for a share class.
        listed: dict[str, str] = {}
        for row in sorted(s.scalars(select(IndexConstituent).where(
                IndexConstituent.ticker.in_([*codes, *(code.replace("-", ".") for code in codes)]))),
                key=lambda row: row.index_name != "sp500"):
            if row.cik:
                listed.setdefault(code_key(row.ticker), row.cik)
        for code in codes:
            security = securities.get(code)
            issuer_id = (security.issuer_id if security else None) or listed.get(code)
            issuer = s.get(Issuer, issuer_id) if issuer_id else None
            same = next((item for item in items if issuer and item["id"] == issuer.id), None)
            if same:
                if code not in same["ticker"].split(", "):
                    same["ticker"] += ", " + code
                continue
            if issuer is None and any(item["ticker"] == code for item in items):
                continue
            items.append({
                "id": issuer.id if issuer else (security.id if security else code),
                "kind": "company" if issuer else "security",
                "name": issuer.name if issuer else (security.name if security and security.name else code),
                "ticker": code, "security_id": security.id if security else None,
                "issuer_id": issuer.id if issuer else None, "alias": alias,
                "href": "/companies/" + issuer.id if issuer else "/analysis/monthly?tickers=" + code,
            })
    return items


def providers():
    contract = source_contract()
    return {
        "items": [
            {
                "id": "sec",
                "name": msg("provider.sec.name"),
                "configured": sec_configured(),
                "status": "CONFIGURED" if sec_configured() else "NEEDS_CONFIG",
                "message": msg("provider.sec.configured" if sec_configured()
                               else "provider.sec.needs_config"),
                "budget": msg("provider.sec.budget"),
            },
            {
                "id": "yfinance",
                "name": msg("provider.yahoo.name"),
                "configured": True,
                "status": "AVAILABLE" if contract["verified"] else "UNVERIFIED",
                "message": msg("provider.yahoo.verified" if contract["verified"]
                               else "provider.yahoo.unverified"),
                "budget": msg("provider.yahoo.budget"),
            },
        ],
        "data": {},
    }
