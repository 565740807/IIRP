"""Does every stock still belong to one company, with a share count that fits? Checked daily.

A stock's company, its share count and its splits come from several sources (SEC, the index
lists, Yahoo, two hand-kept tables). When one of them goes wrong or lags, the pages show numbers
that look right. Each company-size run therefore checks the stocks with long-term prices (index
members, watched stocks, former members still traded) from saved rows, with the values it is
about to save, and keeps what does not fit in its result (``KEY``); the system health lists it
(``health_groups``). Thresholds are in ``[identity]`` of config/company-size.toml. Nothing is
requested and nothing is changed.

- ``company``: the stock, the saved lists and the open membership intervals name different
  companies (CIK);
- ``new_cik``: a company of the same name has begun to file under the stock's code while its own
  filings stopped (``iirp.market.predecessors.pair``), and the two are not joined yet;
- ``sec_code``: SEC's ticker table (``iirp.sec.ticker_table``, read weekly) gives a member's or
  watched stock's code to another company, or lists its company under another code only;
- ``no_cap``: a member or watched stock with a recent close has no market cap;
- ``count``: the share count is ``difference`` or more off the company's newest cover page;
- ``old_count``: the count is older than ``quarterly_days`` though the company files quarterly;
- ``split``: a split was applied to a count, and ``split_days`` later no newer count has
  confirmed it (a depositary share's new ratio is saved as a split too), or its ratio does not
  tell what it did to the shares (a consolidation on a spin-off's day).
"""
import logging
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import func, select, text

from iirp.market import company_size as size
from iirp.market.membership import key
from iirp.market.predecessors import pair, replaced, same_name
from iirp.market.splits import as_shares
from iirp.messages import msg
from iirp.models import (
    Filing,
    IndexConstituent,
    IndexMembership,
    Issuer,
    IssuerPredecessor,
    Job,
    LongPriceSeries,
    Security,
    SecXbrlConcept,
    SecXbrlFiling,
    WatchlistItem,
)
from iirp.sec import ticker_table

KEY = "identity"
KINDS = ("company", "new_cik", "sec_code", "no_cap", "count", "old_count", "split")
SHOWN = 10
BATCH = 50
# A company that began to file longer ago than this is not a new one.
NEW_DAYS = 400
# Each company's newest cover-page count: a backward range of the primary key per company.
COVERS = text(
    "SELECT company.cik, fact.period_end, fact.value"
    " FROM unnest(CAST(:ciks AS varchar[])) AS company(cik) CROSS JOIN LATERAL ("
    "  SELECT period_end, value FROM sec_xbrl_fact WHERE cik = company.cik"
    "   AND concept_id = :concept AND period_end <= :day"
    "  ORDER BY period_end DESC, days DESC, filing_id DESC LIMIT 1) AS fact")


def settings() -> dict:
    return size.config()[KEY]


def _tracked(s) -> tuple[dict, set[str]]:
    """The current members' companies by code, {code: {CIK}} from the lists and the open
    intervals (a watched stock may have none), and the watched codes."""
    named = {}
    for ticker, cik in s.execute(select(IndexConstituent.ticker, IndexConstituent.cik).union_all(
            select(IndexMembership.ticker, IndexMembership.cik)
            .where(IndexMembership.removed_on.is_(None)))):
        named.setdefault(key(ticker), set()).update({cik} - {None})
    watched = {key(ticker) for ticker in s.scalars(select(WatchlistItem.ticker))}
    for code in watched:
        named.setdefault(code, set())
    return named, watched


def linked_stocks(s) -> dict[str, str | None]:
    """{code: CIK} of the stocks with a long-term series."""
    from iirp.market.long_prices import funds

    skipped = funds()
    rows = s.execute(select(LongPriceSeries.symbol, Security.issuer_id)
                     .join(Security, Security.id == LongPriceSeries.security_id)
                     .where(LongPriceSeries.active.is_(True),
                            Security.instrument.not_in(("ETF", "INDEX"))))
    return {symbol: cik for symbol, cik in rows if symbol not in skipped}


def companies(named, linked) -> list[dict]:
    return [{"kind": "company", "code": code, "ciks": sorted({cik, *named[code]})}
            for code, cik in sorted(linked.items()) if cik and named.get(code, set()) - {cik}]


def new_ciks(s, linked, day) -> list[dict]:
    codes = {cik: code for code, cik in linked.items() if cik}
    filed = func.replace(func.upper(func.trim(Issuer.ticker)), ".", "-")
    joined = set(s.scalars(select(IssuerPredecessor.predecessor_id)))
    found = []
    for new, code in s.execute(select(Issuer, filed).where(filed.in_(sorted(linked)))
                               .order_by(Issuer.id)).all():
        cik = linked[code]
        if cik is None or new.id in codes or new.id in joined or cik in joined:
            continue
        old = s.get(Issuer, cik)
        if not same_name(old.name, new.name) or not s.scalar(
                select(Filing.accession).where(Filing.issuer_id == new.id).limit(1)):
            continue
        relation = pair(s, code, old, new, new.name)
        if relation and relation["effective_date"] > day - timedelta(days=NEW_DAYS):
            found.append({"kind": "new_cik", "code": code, "name": new.name, "cik": new.id,
                          "since": str(relation["effective_date"])})
    return found


def sec_codes(named, linked, rows, told, joined=()) -> list[dict]:
    """The members and watched stocks SEC's table (``rows``: code, CIK, name) puts elsewhere;
    ``told``: the codes already told to be under a new CIK. The table may still name the company
    a stock's replaced (``joined``: replaced CIK, its successor)."""
    by_code, by_cik = {}, {}
    for code, cik, name in rows:
        by_code.setdefault(code, {})[cik] = name
        by_cik.setdefault(cik, []).append(code)
    found = []
    for code, cik in sorted(linked.items()):
        listed = by_code.get(code, {})
        if not cik or code not in named or code in told or cik in listed or any(
                (other, cik) in joined for other in listed):
            continue
        if listed:
            other, name = min(listed.items())
            found.append({"kind": "sec_code", "code": code, "to": f"{name or other}, {other}"})
        elif cik in by_cik:
            found.append({"kind": "sec_code", "code": code, "to": ", ".join(by_cik[cik])})
    return found


def _covers(s, ciks, day) -> dict[str, tuple[date, Decimal]]:
    concept = s.scalar(select(SecXbrlConcept.id).where(
        SecXbrlConcept.taxonomy == "dei",
        SecXbrlConcept.name == "EntityCommonStockSharesOutstanding"))
    found = {}
    for start in range(0, len(ciks) if concept is not None else 0, BATCH):
        for cik, end, value in s.execute(COVERS, {"ciks": ciks[start:start + BATCH],
                                                  "concept": concept, "day": day}):
            found[cik] = (end, value)
    return found


def _quarterly(s, ciks, day) -> set[str]:
    return set(s.scalars(select(SecXbrlFiling.cik).where(
        SecXbrlFiling.cik.in_(sorted(ciks)), SecXbrlFiling.form == "10-Q",
        SecXbrlFiling.filed > day - timedelta(days=400)).distinct()))


def _unconfirmed(fact, row, day) -> dict | None:
    """The first split applied to the row's count that no newer count has confirmed."""
    listing = size.listing_changes(row["symbol"])
    for split_day, ratio in fact["splits"]:
        if split_day <= str(row["shares_as_of"]) or split_day in listing:
            continue
        unclear = Decimal(ratio) < 1 and not as_shares(Decimal(ratio))
        if unclear or (day - date.fromisoformat(split_day)).days > settings()["split_days"]:
            return {"kind": "split", "code": row["symbol"], "on": split_day,
                    "ratio": f"{Decimal(ratio).normalize():f}"}
    return None


def counts(s, named, facts, rows, at) -> list[dict]:
    """The findings about the share counts of ``rows`` (``company_size.stock_size``)."""
    day, rules, found = at.date(), settings(), []
    covers = _covers(s, sorted({row["cik"] for row in rows if row["cik"]}), day)
    limit = day - timedelta(days=rules["quarterly_days"])
    quarterly = _quarterly(s, {row["cik"] for row in rows
                               if row["shares_as_of"] and row["shares_as_of"] < limit}, day)
    for row in rows:
        code, fact = row["symbol"], facts[row["symbol"]]
        if row["market_cap"] is None:
            if code in named:
                found.append({"kind": "no_cap", "code": code})
            continue
        if row["shares_as_of"] < limit and row["cik"] in quarterly:
            found.append({"kind": "old_count", "code": code, "on": str(row["shares_as_of"])})
        if split := _unconfirmed(fact, row, day):
            found.append(split)
        end, value = covers.get(row["cik"], (None, None))
        if end is None or end < row["shares_as_of"]:
            continue
        newest = size.stock_size(fact, SimpleNamespace(shares=value, as_of=end, source="cover"), at)
        if not newest["shares"]:
            continue
        off = float(row["shares"] / newest["shares"])
        # A cover page in another unit says nothing about the count.
        if 1 / size.WRONG_UNIT < off < size.WRONG_UNIT and abs(off - 1) >= rules["difference"]:
            found.append({"kind": "count", "code": code, "off": round(off - 1, 3), "on": str(end)})
    return found


def check(s, prices, at) -> dict:
    """{"found": the findings, "checked": how many stocks} for a company-size run's price facts.
    ``matters`` marks a watched stock and one of the ``largest`` members, which other
    features read."""
    named, watched = _tracked(s)
    linked = linked_stocks(s)
    recent = at.date() - timedelta(days=size.config()["refresh"]["max_close_age_days"])
    facts = {fact["symbol"]: fact for fact in prices
             if fact["symbol"] in linked and date.fromisoformat(fact["close_on"]) >= recent}
    rows = size.sizes(s, list(facts.values()), at)
    joining = new_ciks(s, linked, at.date())
    found = [*companies(named, linked), *joining,
             *sec_codes(named, linked, ticker_table.rows(s), {item["code"] for item in joining},
                        {(old, new) for old, new, _ in replaced(s, filter(None, linked.values()))}),
             *counts(s, named, facts, rows, at)]
    members = [row for row in rows if row["market_cap"] and row["symbol"] in named]
    largest = sorted(members, key=lambda row: -row["market_cap"])[:settings()["largest"]]
    matters = watched | {row["symbol"] for row in largest}
    return {"checked": len(linked),
            "found": [{**item, "matters": item["code"] in matters} for item in found]}


def checked(s, prices, at) -> dict:
    """``check``, whose failure is logged and kept as such, and leaves the run going."""
    try:
        with s.begin_nested():
            return check(s, prices, at)
    except Exception as exc:
        logging.exception("company identity check failed")
        return {"failed": type(exc).__name__}


def latest(s) -> dict:
    """The latest check in a successful run, skipping runs that did not check identity."""
    found = s.scalar(select(Job.result).where(
        Job.kind == size.KIND, Job.status == "SUCCEEDED", Job.result.has_key(KEY))
        .order_by(Job.finished_at.desc()).limit(1))
    return (found or {}).get(KEY) or {}


def _item(finding) -> str:
    detail = {"company": lambda: " / ".join(finding["ciks"]),
              "new_cik": lambda: f"{finding['name']}, {finding['since']}",
              "sec_code": lambda: finding["to"],
              "count": lambda: f"{finding['off'] * 100:+.0f}%, {finding['on']}",
              "old_count": lambda: finding["on"],
              "split": lambda: f"{finding['ratio']}, {finding['on']}"}.get(finding["kind"])
    return f"{finding['code']} ({detail()})" if detail else finding["code"]


def health_groups(s, _current) -> list[dict]:
    """A group of the system health per kind of finding. They stand until the data or a table is
    put right, so they are not escalated."""
    result = latest(s)
    base = {"severity": "warning", "raised": None, "action": None}
    if result.get("failed"):
        return [{"key": "identity_failed", **base,
                 "message": msg("health.identity_failed", error=result["failed"])}]
    groups = []
    for kind in KINDS:
        found = [item for item in result.get("found", []) if item["kind"] == kind]
        if found:
            groups.append({"key": f"identity|{kind}", "count": len(found), **base, "message": msg(
                f"health.identity_{kind}", count=len(found),
                stocks=[_item(item) for item in found[:SHOWN]])})
    return groups
