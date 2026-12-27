"""Each covered stock's checkup: nine facts, where each stands among the S&P 500 members, and
whether it falls below a lenient bar (display only, no signal).

| key | fact | below the bar when | compared with |
|---|---|---|---|
| net_income | trailing twelve months' net income | ≤ 0 | — |
| cash_flow | trailing twelve months' operating cash flow | ≤ 0 | — |
| accruals | (net income − operating cash flow) ÷ average total assets | highest 10% | S&P 500 |
| dilution | change of the share count over a year, splits taken out | > +10% | — |
| leverage | (total assets − equity, minority interest included) ÷ total assets | highest 10% | same sector |
| gross_profit | trailing gross profit ÷ total assets | lowest 10% | same sector |
| liquidity | median dollar volume of the last 20 sessions | < $20 million | — |
| momentum | total return from 12 months to 1 month ago | lowest 10% | S&P 500 |
| volatility | standard deviation of the last 252 daily total returns | highest 10% | S&P 500 |

Financial values are those filed by now (``iirp.checkup.facts``); one whose period ended more
than ``STALE`` ago is missing. Banks, insurers, brokers, custody banks and consumer lenders
(``_financial``: their GICS classification, or Yahoo's industry for a company outside the
S&P 500) are not judged on cash flow, accruals, leverage and gross profit, whose meaning differs
for them: customers' money moves through their cash flow and stands among their debts. Health
insurers are not judged on gross profit: the care they pay for is not in their cost of revenue. A
rank needs ``MIN_GROUP`` compared members with a value
(``MIN_SECTOR`` within a sector: communication services has about 20 companies, fewer with a
gross profit); the compared members are the current S&P 500 members (left out of the items they
are not judged on), the sector ones by their GICS sector. ``percentile``: the share of the
compared members with a lower value.

Prices are the saved daily bars (``long_price_bar``), read in groups of ``SERIES_PER_READ``
series, the newest ``SESSIONS`` bars of each.
"""

import hashlib
import json
import statistics
from datetime import date, datetime, timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert

from iirp.checkup.facts import jsonable
from iirp.checkup.models import CheckupFinancials, CheckupState, StockCheckup
from iirp.market.classification import sectors_of, sub_industry_groups
from iirp.market.split_reads import share_splits
from iirp.models import IndexConstituent, LongPriceSeries, Security

STALE = timedelta(days=456)
MIN_GROUP = 20
MIN_SECTOR = 10
SERIES_PER_READ = 50
SESSIONS = 300
YEAR, MONTH = 252, 21
LIQUIDITY = 20_000_000
DILUTION = 0.10
TAIL = 0.10
FINANCIAL_GROUPS = ("banks", "insurance")
FINANCIAL_SUB_INDUSTRIES = ("Investment Banking & Brokerage", "Consumer Finance")
# GICS puts them with the asset managers, which hold no customers' deposits.
CUSTODY_BANKS = ("BNY", "NTRS", "STT")
YAHOO_FINANCIALS = ("Banks", "Insurance", "Capital Markets")
# Yahoo's industry of every health insurer; GICS has CVS Health and Cigna among care services.
HEALTH_INSURERS = "Healthcare Plans"
NOT_FOR_FINANCIALS = ("cash_flow", "accruals", "leverage", "gross_profit")
# (key, bar, compared with): "high" / "low" are ranks within the compared group.
ITEMS = (
    ("net_income", "not_positive", None), ("cash_flow", "not_positive", None),
    ("accruals", "high", "sp500"), ("dilution", "above", None),
    ("leverage", "high", "sector"), ("gross_profit", "low", "sector"),
    ("liquidity", "below", None), ("momentum", "low", "sp500"),
    ("volatility", "high", "sp500"),
)
BARS = text(
    "SELECT series.id, bar.session_date, bar.close, bar.volume, bar.dividends"
    " FROM unnest(CAST(:ids AS varchar[])) AS series(id) CROSS JOIN LATERAL ("
    "  SELECT session_date, close, volume, dividends FROM long_price_bar"
    "  WHERE cache_id = series.id AND status = 'VALID'"
    "  ORDER BY session_date DESC LIMIT :sessions) AS bar")


def price_facts(bars: list[tuple]) -> dict:
    """Liquidity, momentum and volatility from (session, close, volume, dividend), oldest first."""
    result = {"session": bars[-1][0] if bars else None}
    traded = [float(close) * float(volume) for _day, close, volume, _div in bars[-20:]
              if volume is not None]
    result["liquidity"] = statistics.median(traded) if len(traded) >= 20 else None
    returns = [(float(close) + float(dividend or 0)) / float(previous[1]) - 1
               for previous, (_day, close, _volume, dividend) in zip(bars, bars[1:])
               if float(previous[1]) > 0]
    if len(returns) >= YEAR:
        last = returns[-YEAR:]
        result["volatility"] = statistics.pstdev(last)
        growth = 1.0
        for value in last[:-MONTH]:
            growth *= 1 + value
        result["momentum"] = growth - 1
    else:
        result["volatility"] = result["momentum"] = None
    return result


def read_prices(s, symbols: list[str]) -> dict[str, dict]:
    """Each code's price facts, read in groups of series."""
    series = dict(s.execute(select(LongPriceSeries.id, LongPriceSeries.symbol)
                            .where(LongPriceSeries.symbol.in_(symbols))).all())
    found: dict[str, dict] = {}
    ids = sorted(series)
    for start in range(0, len(ids), SERIES_PER_READ):
        bars: dict[str, list] = {}
        for cache_id, day, close, volume, dividend in s.execute(
                BARS, {"ids": ids[start:start + SERIES_PER_READ], "sessions": SESSIONS}):
            bars.setdefault(cache_id, []).append((day, close, volume, dividend))
        for cache_id, rows in bars.items():
            found[series[cache_id]] = price_facts(sorted(rows))
    return found


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _fresh(point: dict | None, today: date) -> dict | None:
    return point if point and _day(point["end"]) >= today - STALE else None


def _factor(splits, day: str | None) -> float:
    """The splits after ``day`` as one multiple of a share count (1 when none or not known)."""
    factor = splits.factor(_day(day)) if splits and day else None
    return float(factor) if factor else 1.0


def _basis(point: dict, values: dict) -> str:
    """The day whose shares a count is in (``iirp.checkup.facts``); values read before it was
    kept: an average's filing date, a cover's own date."""
    return point.get("basis") or point[
        "filed" if values.get("shares_source") == "average" else "end"]


def financial_facts(values: dict, splits, today: date) -> dict[str, tuple]:
    """Each financial item as (value, period end, filed) or (None, reason)."""
    ttm = values.get("ttm") or {}
    income, cash, gross = (_fresh(ttm.get(name), today)
                           for name in ("net_income", "cfo", "gross_profit"))
    assets, prior = _fresh(values.get("assets"), today), values.get("assets_prior")
    equity = values.get("equity")
    found = {"net_income": income and (income["value"], income["end"], income["filed"]),
             "cash_flow": cash and (cash["value"], cash["end"], cash["filed"])}
    same = income and cash and abs((_day(income["end"]) - _day(cash["end"])).days) <= 7
    if same and assets and prior and assets["value"] + prior["value"] > 0:
        average = (assets["value"] + prior["value"]) / 2
        found["accruals"] = ((income["value"] - cash["value"]) / average, income["end"],
                             max(income["filed"], cash["filed"], assets["filed"]))
    if assets and assets["value"] > 0 and equity:
        found["leverage"] = ((assets["value"] - equity["value"]) / assets["value"],
                             assets["end"], max(assets["filed"], equity["filed"]))
    if assets and assets["value"] > 0 and gross:
        found["gross_profit"] = (gross["value"] / assets["value"], gross["end"],
                                 max(gross["filed"], assets["filed"]))
    shares, before = _fresh(values.get("shares"), today), values.get("shares_prior")
    if shares and before and before["value"] > 0:
        now_count, then_count = (point["value"] * _factor(splits, _basis(point, values))
                                 for point in (shares, before))
        found["dilution"] = (now_count / then_count - 1, shares["end"], shares["filed"])
    return {key: value for key, value in found.items() if value}


def least(compare: str | None) -> int:
    """Compared members a rank needs."""
    return MIN_SECTOR if compare == "sector" else MIN_GROUP


def percentile(value: float, group: list[float], needed: int = MIN_GROUP) -> float | None:
    return sum(other < value for other in group) / len(group) if len(group) >= needed else None


def _below_bar(bar: str, value: float, group: list[float], needed: int = MIN_GROUP) -> bool | None:
    if bar == "not_positive":
        return value <= 0
    if bar == "above":
        return value > DILUTION
    if bar == "below":
        return value < LIQUIDITY
    if len(group) < needed:
        return None
    higher = sum(other > value for other in group) / len(group)
    lower = sum(other < value for other in group) / len(group)
    return higher < TAIL if bar == "high" else lower < TAIL


def _financial(symbol: str, sub_industry: str | None, group: str | None, member: bool,
               yahoo: str) -> bool:
    """Whether a company is one of the financial companies ``NOT_FOR_FINANCIALS`` leaves out."""
    if not member:
        return yahoo.startswith(YAHOO_FINANCIALS)
    return (group in FINANCIAL_GROUPS or sub_industry in FINANCIAL_SUB_INDUSTRIES
            or symbol in CUSTODY_BANKS)


def _applies(company: dict, key: str) -> bool:
    """Whether a company is judged on an item."""
    if company["financial"] and key in NOT_FOR_FINANCIALS:
        return False
    return not (company["health_insurer"] and key == "gross_profit")


def judge(companies: dict[str, dict]) -> dict[str, dict]:
    """The served checkup of each company from its facts (``facts``: item → (value, ...)),
    sector, membership and whether it is a financial company or a health insurer."""
    groups: dict[tuple, list[float]] = {}
    for company in companies.values():
        if not company["member"]:
            continue
        for key, _bar, compare in ITEMS:
            got = company["facts"].get(key)
            if compare and got and _applies(company, key):
                scope = company["sector"] if compare == "sector" else "sp500"
                groups.setdefault((key, scope), []).append(got[0])
    result = {}
    for issuer, company in companies.items():
        items = []
        for key, bar, compare in ITEMS:
            item = {"key": key, "bar": bar, "compared": compare}
            got = company["facts"].get(key)
            scope = company["sector"] if compare == "sector" else compare
            group = groups.get((key, scope), []) if compare else []
            if not _applies(company, key):
                item.update(state="not_applicable")
            elif got is None:
                item.update(state="missing", reason=company["missing"].get(key, "no_value"))
            else:
                value, *dates = got
                needed = least(compare)
                item.update(state="ok", value=value, below=_below_bar(bar, value, group, needed),
                            percentile=percentile(value, group, needed) if compare else None,
                            group_size=len(group) if compare else None)
                item.update(dict(zip(("end", "filed") if len(dates) == 2 else ("session",),
                                     dates)))
                if compare and len(group) < needed:
                    item["reason"] = "small_group"
            items.append(item)
        result[issuer] = jsonable({
            "symbol": company["symbol"], "sector": company["sector"],
            "sector_source": company["sector_source"], "member": company["member"],
            "financial": company["financial"], "financials": company["financials"],
            "items": items,
            "below": sum(1 for item in items if item.get("below")),
            "judged": sum(1 for item in items if item.get("below") is not None),
            "history": company["history"], "as_of": company["session"],
        })
    return result


def _missing(row: CheckupFinancials | None) -> str:
    if row is None or row.status == "new":
        return "not_read"
    if row.status == "none":
        return "no_xbrl"
    if row.values.get("ifrs"):
        return "ifrs_only"
    return "stale_or_absent" if row.status == "ok" else "read_failed"


def gather(s, covered: dict[str, str], today: date) -> dict[str, dict]:
    """Every covered company's inputs to ``judge``."""
    symbols = sorted(set(covered.values()))
    members = {cik: (industry, sub) for cik, industry, sub in s.execute(
        select(IndexConstituent.cik, IndexConstituent.industry, IndexConstituent.sub_industry)
        .where(IndexConstituent.index_name == "sp500", IndexConstituent.cik.is_not(None)))}
    sectors = sectors_of(s, symbols)
    industries = {symbol: (metadata or {}).get("industry") for symbol, metadata in s.execute(
        select(Security.symbol, Security.metadata_json).where(Security.symbol.in_(symbols)))}
    groups = sub_industry_groups()
    splits = share_splits(s, symbols)
    prices = read_prices(s, symbols)
    companies = {}
    issuers = sorted(covered)
    for start in range(0, len(issuers), 100):
        rows = {row.issuer_id: row for row in s.scalars(select(CheckupFinancials).where(
            CheckupFinancials.issuer_id.in_(issuers[start:start + 100])))}
        for issuer in issuers[start:start + 100]:
            symbol, row = covered[issuer], rows.get(issuer)
            member = members.get(issuer)
            yahoo = industries.get(symbol) or ""
            sub_industry = member[1] if member else None
            financial = _financial(symbol, sub_industry, groups.get(sub_industry or ""),
                                   member is not None, yahoo)
            values = row.values if row and row.status == "ok" else {}
            found = financial_facts(values, splits.get(symbol), today) if values else {}
            price = prices.get(symbol, {})
            for key in ("liquidity", "momentum", "volatility"):
                if price.get(key) is not None:
                    found[key] = (price[key], price["session"])
            missing = {key: _missing(row) for key, *_ in ITEMS}
            missing.update({key: "short_history" if price else "no_prices"
                            for key in ("liquidity", "momentum", "volatility")})
            companies[issuer] = {
                "symbol": symbol, "member": member is not None, "financial": financial,
                "health_insurer": yahoo == HEALTH_INSURERS,
                "sector": sectors.get(symbol),
                "sector_source": "sp500_gics" if member else (
                    "yahoo" if sectors.get(symbol) else "none"),
                "facts": found, "missing": missing, "session": price.get("session"),
                "history": _history(values.get("quarters") or [], splits.get(symbol)),
                "financials": {"status": row.status if row else "new",
                               "fetched_at": row.fetched_at if row else None,
                               "latest_filed": row.latest_filed if row else None,
                               "shares_source": values.get("shares_source")},
            }
    return companies


def _history(quarters: list[dict], splits) -> list[dict]:
    """The quarters with share counts on today's basis (splits since taken out)."""
    return [{**quarter, "shares": quarter["shares"] * _factor(
        splits, quarter.get("shares_basis") or quarter["end"])
             if quarter.get("shares") else None} for quarter in quarters]


def inputs(s, covered: dict[str, str], today: date) -> dict:
    """What a computation reads: the day, the newest saved session and fetched facts, the
    covered companies. A computation is due once these differ from the last one's."""
    symbols = sorted(set(covered.values()))
    session_day = s.scalar(select(func.max(LongPriceSeries.end_date))
                           .where(LongPriceSeries.symbol.in_(symbols))) if symbols else None
    attempted = s.scalar(select(func.max(CheckupFinancials.attempted_at)))
    listed = json.dumps(sorted(covered.items())).encode()
    return jsonable({"day": today, "session": session_day,
                     "facts": attempted.isoformat() if attempted else None,
                     "covered": hashlib.sha256(listed).hexdigest()[:16]})


def due(s, wanted: dict) -> bool:
    state = s.get(CheckupState, 1)
    return state is None or (state.computed or {}).get("inputs") != wanted


def store(s, results: dict[str, dict], at: datetime) -> None:
    """Save a group of computed checkups."""
    if results:
        rows = [{"issuer_id": issuer, "symbol": payload["symbol"],
                 "as_of": _day(payload["as_of"]), "computed_at": at, "payload": payload}
                for issuer, payload in results.items()]
        statement = insert(StockCheckup).values(rows)
        s.execute(statement.on_conflict_do_update(
            index_elements=[StockCheckup.issuer_id],
            set_={name: statement.excluded[name]
                  for name in ("symbol", "as_of", "computed_at", "payload")}))


def finish(s, covered: dict[str, str], wanted: dict, at: datetime) -> None:
    """Drop the checkups of companies no longer covered and record the computation."""
    s.execute(delete(StockCheckup).where(StockCheckup.issuer_id.not_in(sorted(covered))))
    state = s.get(CheckupState, 1, with_for_update=True)
    state.computed = {**state.computed, "inputs": wanted, "at": at.isoformat(),
                      "companies": len(covered)}
    state.updated_at = at
