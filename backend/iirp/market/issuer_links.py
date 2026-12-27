"""Link the stocks of long-term series to their SEC issuer (CIK), from saved evidence only.

The evidence is the CIK each saved index list gives a member (``IndexConstituent``),
the CIK of membership intervals (``IndexMembership``), and SEC's ticker table
(company_tickers_exchange.json): the one an SEC identity job has just read, else the codes
kept from the last one read (``Issuer.sec_tickers``), so a stock in no index (a watched
one) is linked on the next planning round, not only after a later identity job. Nothing
is requested here. Codes compare in the series form: upper case, "." read as "-"
(BRK.B is BRK-B).

A stock is linked when all evidence naming its code names one CIK. A code named
with two or more CIKs (two lists, a list and SEC's table, or a code used by two
companies over time) stays unlinked and is reported as a conflict: in the result,
and in the log line of a run that links other stocks. A stock already
linked is relinked only to the company that replaced its own (``predecessors.follow``), and
funds and indexes (``long_prices.funds``) are left alone. A code named with a predecessor issuer and its successor
(``iirp.market.predecessors``) is the successor's. A new issuer takes SEC's name from
the table over a list's short name, and a linked issuer without saved filings is
renamed to SEC's (``sec_names``); filings name the others. Running again links nothing new:
the result depends only on the evidence.
"""
import base64
import logging

from sqlalchemy import String, cast, func, select
from sqlalchemy.dialects.postgresql import ARRAY, array, insert

from iirp.market.membership import key
from iirp.market.predecessors import follow
from iirp.models import (
    Filing,
    IndexConstituent,
    IndexMembership,
    Issuer,
    IssuerPredecessor,
    LongPriceSeries,
    Security,
)

# Conflicts named in one log line; the count is always logged.
LOGGED_CONFLICTS = 20


def ticker_table(response):
    """SEC's ticker table as an SEC identity job read it, or [] when it did not read it."""
    from iirp.sec.parse import TICKERS_URL, parse_company_tickers

    for document in response.get("source_documents", []):
        if document.get("url") == TICKERS_URL and "payload" in document:
            payload = document["payload"]
            return parse_company_tickers(base64.b64decode(payload)
                                         if document.get("encoding") == "base64" else payload.encode())
    return []


def _unlinked(s):
    """Unlinked stocks of long-term series as {compared code: security}."""
    from iirp.market.long_prices import funds

    skipped = funds()
    rows = s.scalars(select(Security).join(LongPriceSeries, LongPriceSeries.security_id == Security.id)
                     .where(Security.issuer_id.is_(None), Security.instrument.not_in(("ETF", "INDEX")))
                     .order_by(Security.symbol, Security.id))
    found = {}
    for security in rows:
        if security.symbol not in skipped:
            found.setdefault(key(security.symbol), security)
    return found


def _evidence(s, codes, table):
    """{compared code: {CIK: name}} from the saved lists, intervals and SEC's table (or the
    codes kept from it)."""
    named = {}

    def add(ticker, cik, name):
        code = key(ticker)
        if cik and code in codes:
            named.setdefault(code, {}).setdefault(str(cik).zfill(10), name)

    # SEC's table first: its name is the one kept.
    for row in table:
        add(row["ticker"], row["cik"], row.get("name"))
    if not table:
        # The codes kept from the last table read, in the compared form ("LEN, LEN-B").
        saved = cast(func.string_to_array(Issuer.sec_tickers, ", "), ARRAY(String))
        for cik, name, listed in s.execute(select(Issuer.id, Issuer.name, Issuer.sec_tickers)
                                           .where(saved.op("&&")(array(codes)))):
            for ticker in listed.split(", "):
                add(ticker, cik, name)
    listed = func.replace(func.upper(IndexConstituent.ticker), ".", "-")
    for ticker, cik, name in s.execute(select(IndexConstituent.ticker, IndexConstituent.cik,
                                              IndexConstituent.name)
                                       .where(IndexConstituent.cik.is_not(None), listed.in_(codes))):
        add(ticker, cik, name)
    for ticker, cik in s.execute(select(IndexMembership.ticker, IndexMembership.cik)
                                 .where(IndexMembership.cik.is_not(None),
                                        IndexMembership.ticker.in_(codes))):
        add(ticker, cik, None)
    return named


def link(s, table=()):
    """Link unlinked stocks whose code has exactly one CIK; inside the caller's transaction.

    ``table`` is SEC's ticker table (``ticker_table``) when one was just read; without one the
    codes kept from the last one read are used. Returns
    ``{"linked": {code: CIK}, "conflicts": {code: [CIK, ...]}}``.
    """
    follow(s)
    stocks = _unlinked(s)
    if not stocks:
        return {"linked": {}, "conflicts": {}}
    named = _evidence(s, sorted(stocks), table)
    replaced = dict(s.execute(select(IssuerPredecessor.predecessor_id,
                                     IssuerPredecessor.successor_id)).all())
    linked, conflicts = {}, {}
    for code, ciks in sorted(named.items()):
        for old in [cik for cik in ciks if replaced.get(cik) in ciks]:
            del ciks[old]
        if len(ciks) > 1:
            conflicts[code] = sorted(ciks)
            continue
        (cik, name), = ciks.items()
        security = stocks[code]
        s.execute(insert(Issuer).values(id=cik, name=name or security.name or security.symbol)
                  .on_conflict_do_nothing(index_elements=[Issuer.id]))
        security.issuer_id = linked[code] = cik
    s.flush()
    # Reconciling runs every planning round: only a run that links something is logged.
    if linked:
        logging.info("issuer links: linked=%d conflicts=%d %s", len(linked), len(conflicts),
                     " ".join(f"{code}={'/'.join(ciks)}"
                              for code, ciks in list(conflicts.items())[:LOGGED_CONFLICTS]))
    return {"linked": linked, "conflicts": conflicts}


def sec_names(s, table) -> int:
    """Name the issuers without saved filings as SEC's table does; returns the count renamed."""
    names = {}
    for row in table:
        names.setdefault(str(row["cik"]).zfill(10), row.get("name"))
    names = {cik: name for cik, name in names.items() if name}
    if not names:
        return 0
    renamed = 0
    for issuer in s.scalars(select(Issuer).where(
            Issuer.id.in_(select(Security.issuer_id).where(Security.issuer_id.is_not(None))),
            ~select(Filing.accession).where(Filing.issuer_id == Issuer.id).exists())):
        if names.get(issuer.id) and issuer.name != names[issuer.id]:
            issuer.name, renamed = names[issuer.id], renamed + 1
    s.flush()
    return renamed
