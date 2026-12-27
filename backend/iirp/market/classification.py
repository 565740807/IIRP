"""Index membership marks and the stock → sector classification.

Membership: a company belongs to an index when its CIK is in that index's saved list,
or its ticker is (``.`` and ``-`` treated alike, as in the Insider overview filter).
The lists are unofficial weekly copies (``iirp.market.constituents``).

Classification, in order:

1. In the S&P 500 list: the list's GICS sector, and its GICS sub-industry mapped to
   one of the 25 industry groups (config/gics.toml). Source ``sp500_gics``.
2. Otherwise Yahoo's sector, saved by the security identity check (the same get_info
   response, no extra request), mapped through ``[yahoo_sectors]`` in
   config/sector-map.toml. Yahoo's industries are not GICS, so there is no industry
   group. Source ``yahoo``.
3. Otherwise no sector. Source ``none``.

The Nasdaq-100 list's ICB classification is kept as given but not used here. A
security whose identity was checked before the sector was kept has no answer from
Yahoo yet; the read says so (``refresh``) and the page asks once for an identity
refresh. Nothing is backfilled in bulk.
"""

import tomllib
import uuid
from functools import lru_cache

from sqlalchemy import func, literal_column, or_, select

from iirp.config import ROOT
from iirp.market.sic import sic_sector
from iirp.messages import msg
from iirp.models import ACTIVE, IndexConstituent, Issuer, Job, Security, Subscription
from iirp.models.market import FUND

INDEXES = ("sp500", "nasdaq100")
# Issuers whose SIC code one statement reads (primary key lookups).
SIC_CHUNK = 1000


def _ticker(value):
    return (value or "").strip().upper().replace(".", "-")


def check_gics(config: dict, groups_by_id: dict[str, str]) -> dict:
    """Every industry group of the sector map once, with its sector; no sub-industry twice."""
    problem = "config/gics.toml: "
    sectors = set(config["sectors"].values())
    if sectors != set(groups_by_id.values()) or len(config["sectors"]) != len(sectors):
        raise ValueError(problem + "sectors must name each sector of config/sector-map.toml once")
    if set(config["groups"]) != set(groups_by_id):
        raise ValueError(problem + "groups must be exactly the industry groups of config/sector-map.toml")
    seen = set()
    for group, item in config["groups"].items():
        if item["sector"] != groups_by_id[group]:
            raise ValueError(problem + f"{group} belongs to {groups_by_id[group]}")
        for name in item["sub_industries"]:
            if name in seen:
                raise ValueError(problem + f"sub-industry {name!r} appears twice")
            seen.add(name)
    for name, group in config.get("renamed", {}).items():
        if name in seen or group not in groups_by_id:
            raise ValueError(problem + f"renamed {name!r} must be an old name of a known group")
    return config


@lru_cache
def gics() -> dict:
    """config/gics.toml, checked against the sector map once."""
    from iirp.analysis.sectors import industry_groups

    with (ROOT / "config/gics.toml").open("rb") as source:
        config = tomllib.load(source)
    return check_gics(config, {group["id"]: group["sector"] for group in industry_groups()})


@lru_cache
def sub_industry_groups() -> dict[str, str]:
    """GICS sub-industry name → industry group id (current names, then pre-2023 names)."""
    config = gics()
    result = {name: group for group, item in config["groups"].items() for name in item["sub_industries"]}
    return {**config.get("renamed", {}), **result}


def _symbol():
    """A constituent's code as compared, ``.`` read as ``-`` (``ix_index_constituent_symbol``;
    the source's codes are stored upper-case and trimmed). The constants stay in the statement
    so that a prepared statement's plan can still use the index."""
    return func.replace(IndexConstituent.ticker, literal_column("'.'"), literal_column("'-'"))


class Memberships:
    """Index lists loaded once per request; ``of`` answers for one company. ``one`` reads only
    one company's rows, for a page about that company."""

    def __init__(self, s, where=None):
        self.by_cik: dict[str, set[str]] = {}
        self.by_ticker: dict[str, set[str]] = {}
        query = select(IndexConstituent.index_name, IndexConstituent.ticker, IndexConstituent.cik)
        for index, ticker, cik in s.execute(query if where is None else query.where(where)):
            self.by_ticker.setdefault(_ticker(ticker), set()).add(index)
            if cik:
                self.by_cik.setdefault(cik, set()).add(index)

    def of(self, cik=None, ticker=None, tickers=()) -> list[str]:
        found = set(self.by_cik.get(cik, ())) if cik else set()
        for value in (ticker, *tickers):
            if value:
                found |= self.by_ticker.get(_ticker(value), set())
        return [index for index in INDEXES if index in found]

    @classmethod
    def one(cls, s, cik=None, ticker=None) -> list[str]:
        """``of`` for one company from its own rows (by CIK and by code), not the whole list."""
        symbol = _ticker(ticker)
        where = [*([IndexConstituent.cik == cik] if cik else []),
                 *([_symbol() == symbol] if symbol else [])]
        if not where:
            return []
        return cls(s, or_(*where)).of(cik, ticker)

    def mark(self, rows, *, cik="issuer_id", ticker="ticker"):
        """Add ``indexes`` to each row dict from its CIK and ticker fields."""
        for row in rows:
            row["indexes"] = self.of(row.get(cik), row.get(ticker))
        return rows


def _member(s, symbol):
    return s.scalar(select(IndexConstituent).where(
        IndexConstituent.index_name == "sp500", _symbol() == _ticker(symbol)).limit(1))


def _security(s, symbol):
    return s.scalar(select(Security).where(Security.symbol == _ticker(symbol)).order_by(Security.id).limit(1))


def _refresh_job(s, security, *, own=False):
    """The identity refresh on its way for the security; ``own``: in the owner's process, one
    only guests wait for does not count (``iirp.jobs.queue.guests_only``): the owner's page
    reads ``needed`` and asks, and the asking takes that job over (``request_refresh``)."""
    if security is None:
        return None
    found = s.scalars(select(Job.id).where(Job.kind == "market_identity", Job.status.in_(ACTIVE),
                                           Job.target["security_id"].astext == security.id)).all()
    from iirp.access import guest
    from iirp.guest import REQUEST

    if own and found and REQUEST.get() is None and not guest():
        from iirp.jobs.queue import guests_only

        found = [job_id for job_id in found if not guests_only(s, job_id)]
    return found[0] if found else None


def _sector(sector_id):
    from iirp.analysis.sectors import sector_map

    item = next((item for item in sector_map()["sector"] if item["id"] == sector_id), None)
    return {"id": sector_id, "etf": item["etf"]} if item else None


def _group(group_id):
    from iirp.analysis.sectors import industry_groups

    group = next((group for group in industry_groups() if group["id"] == group_id), None)
    if group is None:
        return None
    return {"id": group_id, "etf": group["primary"], "coverage": group["coverage"]}


def classify(s, symbol: str) -> dict:
    """The sector (with its ETF), the industry group (with its primary ETF, if any) and the source,
    with the stock's indexes."""
    from iirp.market.long_prices import reassigned
    from iirp.market.membership import left
    symbol = _ticker(symbol)
    # A code a later company took over never left an index under that company.
    removed = None if reassigned(s, symbol) else left(s, symbol).get(symbol)
    return {**sector_of(s, symbol), "indexes": Memberships.one(s, ticker=symbol),
            "removed_on": removed}


def sector_of(s, symbol: str) -> dict:
    """The sector (with its ETF), the industry group (with its primary ETF, if any) and the
    source."""
    from iirp.analysis.sectors import sector_map
    symbol = _ticker(symbol)
    result = {"symbol": symbol, "source": "none", "sector": None, "industry_group": None,
              "gics_sector": None, "gics_sub_industry": None, "yahoo_sector": None, "yahoo_industry": None,
              "refresh": "none"}
    member = _member(s, symbol)
    if member is not None and member.industry in gics()["sectors"]:
        group = sub_industry_groups().get(member.sub_industry or "")
        result.update(source="sp500_gics", sector=_sector(gics()["sectors"][member.industry]),
                      industry_group=_group(group) if group else None,
                      gics_sector=member.industry, gics_sub_industry=member.sub_industry)
        return result
    security = _security(s, symbol)
    metadata = security.metadata_json if security else {}
    result.update(yahoo_sector=metadata.get("sector"), yahoo_industry=metadata.get("industry"))
    sector = sector_map()["yahoo_sectors"].get(metadata.get("sector") or "")
    if sector:
        result.update(source="yahoo", sector=_sector(sector))
        return result
    if _refresh_job(s, security, own=True):
        result["refresh"] = "pending"
    elif security is None or "sector" not in metadata:
        # Identity checked before the sector was kept (or never): ask once, when needed.
        result["refresh"] = "needed"
    return result


def sectors_of(s, symbols) -> dict[str, str | None]:
    """Each code's sector id by the rules of ``sector_of`` (the S&P 500 list's GICS sector,
    else the saved Yahoo sector), for many codes in two reads; None when neither names one."""
    from iirp.analysis.sectors import sector_map
    wanted = list(dict.fromkeys(_ticker(symbol) for symbol in symbols))
    if not wanted:
        return {}
    normal = func.replace(IndexConstituent.ticker, ".", "-")
    industries = dict(s.execute(select(normal, IndexConstituent.industry).where(
        IndexConstituent.index_name == "sp500", normal.in_(wanted))).all())
    saved = {}
    for symbol, metadata in s.execute(select(Security.symbol, Security.metadata_json)
                                      .where(Security.symbol.in_(wanted)).order_by(Security.id)):
        saved.setdefault(symbol, metadata or {})
    sectors, yahoo = gics()["sectors"], sector_map()["yahoo_sectors"]
    return {key: sectors[industries[key]] if industries.get(key) in sectors
            else yahoo.get(saved.get(key, {}).get("sector") or "") for key in wanted}


def funds(s, symbols) -> set[str]:
    """The codes among ``symbols`` (as given) whose saved security is an exchange-traded fund
    (``Security.instrument``); a code without one, or of unknown kind, is not."""
    wanted = {_ticker(symbol): symbol for symbol in symbols}
    if not wanted:
        return set()
    return {wanted[code] for code in s.scalars(select(Security.symbol).where(
        Security.symbol.in_(wanted), Security.instrument == FUND))}


def request_refresh(s, symbol: str) -> dict:
    """Queue one identity refresh for this symbol if the classification is waiting for it."""
    current = classify(s, symbol)
    if current["refresh"] != "needed":
        return current
    if (pending := _refresh_job(s, _security(s, symbol))) is not None:
        from iirp.jobs.queue import adopt

        # Only a guest's refresh was on its way: the owner's from now on, not a second one.
        adopt(s, s.get(Job, pending), "page", -10)
        return classify(s, symbol)
    from iirp.market.stock_quotes import symbols_for
    from iirp.market.yahoo import digest

    symbol = symbols_for([symbol])[0]
    security = _security(s, symbol)
    if security is None:
        security = Security(symbol=symbol)
        s.add(security)
        s.flush()
    target = {"symbol": security.symbol, "security_id": security.id}
    job = Job(kind="market_identity", title=msg("job.title.default", kind="market_identity", symbol=security.symbol),
              target=target, idempotency_key=digest(["market_identity", target, str(uuid.uuid4())]), priority=-10,
              trigger="automatic")
    s.add(job)
    s.flush()
    # The company page asks on its own when it opens.
    s.add(Subscription(job_id=job.id, source="page"))
    s.flush()
    return classify(s, symbol)


# The industry group of a company whose sector is approximated from its SIC code.
SIC = "sic"


class SavedSectors:
    """The saved classification of many companies at once, in ``classify``'s order.

    The S&P 500 list's GICS sector and industry group (the company matched by CIK,
    else by ticker), else Yahoo's sector saved by the identity check (no industry
    group), else, for the CIKs in ``issuers``, the sector approximated from the issuer's
    SIC code (``iirp.market.sic``; group ``SIC``), else none. Nothing is refreshed or
    requested: a company without a saved sector stays unclassified.
    """

    def __init__(self, s, symbols=(), issuers=()):
        from iirp.analysis.sectors import sector_map

        sectors, groups = gics()["sectors"], sub_industry_groups()
        self.by_cik: dict[str, tuple] = {}
        self.by_ticker: dict[str, tuple] = {}
        for ticker, cik, industry, sub_industry in s.execute(
                select(IndexConstituent.ticker, IndexConstituent.cik, IndexConstituent.industry,
                       IndexConstituent.sub_industry).where(IndexConstituent.index_name == "sp500")):
            if industry not in sectors:
                continue
            value = (sectors[industry], groups.get(sub_industry or ""))
            self.by_ticker[_ticker(ticker)] = value
            if cik:
                self.by_cik[cik] = value
        yahoo = sector_map()["yahoo_sectors"]
        self.by_symbol: dict[str, tuple] = {}
        wanted = sorted({_ticker(symbol) for symbol in symbols if symbol})
        if wanted:
            # The first security of a symbol answers, as in ``classify``.
            for symbol, metadata in s.execute(select(Security.symbol, Security.metadata_json)
                                              .where(Security.symbol.in_(wanted)).order_by(Security.id)):
                sector = yahoo.get((metadata or {}).get("sector") or "")
                self.by_symbol.setdefault(symbol, (sector, None) if sector else (None, None))
        self.by_sic: dict[str, str] = {}
        wanted = sorted(set(filter(None, issuers)))
        for offset in range(0, len(wanted), SIC_CHUNK):
            for cik, code in s.execute(select(Issuer.id, Issuer.sic).where(
                    Issuer.id.in_(wanted[offset:offset + SIC_CHUNK]), Issuer.sic.is_not(None))):
                if sector := sic_sector(code):
                    self.by_sic[cik] = sector

    def of(self, cik=None, ticker=None) -> tuple[str | None, str | None]:
        """(sector id, industry group id); either may be None, the group is ``SIC`` for a
        sector approximated from the SIC code."""
        if cik and cik in self.by_cik:
            return self.by_cik[cik]
        key = _ticker(ticker)
        if key in self.by_ticker:
            return self.by_ticker[key]
        found = self.by_symbol.get(key, (None, None))
        if found[0] is None and cik in self.by_sic:
            return self.by_sic[cik], SIC
        return found
