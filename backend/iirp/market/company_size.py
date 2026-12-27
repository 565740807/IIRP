"""Company size facts: shares outstanding, and per long-term series price, liquidity and value.

Shares come from SEC's XBRL frames (``data.sec.gov/api/xbrl/frames``), which answer one
concept and calendar period for every filer in one request, so a refresh is a fixed
handful of requests (``frame_paths``), never one per company. The count of a company is

1. the newest cover-page count (``dei:EntityCommonStockSharesOutstanding``, source
   ``cover``) of the newest ``cover_quarters`` instant frames;
2. else the newest quarter's weighted-average diluted shares (``diluted``), else basic
   shares (``basic``), of the newest ``average_quarters`` duration frames.

Frames hold only facts filed without a share class. A company that counts each class apart on
its cover page (Alphabet, Meta) is therefore missing from step 1; its weighted average is
usually filed for all classes together (Alphabet's diluted average is about 12.4 billion, all
three classes). A company that files even that by class (Berkshire Hathaway, Visa) is read
from the cover page of its latest annual or quarterly report (``[classes]``, source
``classes``, two requests per company on the runs that read frames): each class's count
times its weight in one counted share, summed. Without a ``[classes]`` entry its size stays
unknown: nothing is estimated. A count older than ``max_age_days`` is not used. A 404 for a
frame or a report (a quarter SEC has not built yet) skips it; any other source error fails
the run and changes nothing saved.

SEC's frames can miss a company's newer reports altogether (in 2026 its XBRL data left out
several quarterly reports of utilities, REITs and banks, Citigroup's for three quarters). On
the runs that read frames, a company of a long-term series whose count is older than
``report_after_days``, or that has none, is looked up in its list of filings; when its newest
annual or quarterly report is not the one counted, the count is read from that report's cover
page (``own_count``, source ``report``) if it is newer. A report already read (``saved``) is
not read again. Most companies' counts grow older than that together, before their annual
reports, so a run stops looking companies up after ``report_seconds`` (within its source time
limit): the rest keep the newest count saved, and each day's run takes them in another order.
A run that fails leaves the frames due, and for the next ``recompute_minutes`` only the price
facts are computed, so a source that cannot be read does not hold back market values. The run's result lists what the two tables below lack (``unregistered``):
neither a depositary share's ratio nor a class's weight is read from SEC, since both are
stated only in the reports' text and change over time.

The count is in the company's own shares. A listed code standing for several of them (an
American depositary share, ``[listed_shares]``) has its count divided by that number.

For each long-term series (``StockSize``): the latest close, the average of close × volume
over the last ``dollar_volume_sessions`` sessions (empty with fewer sessions with volume),
and, when its stock is linked to an issuer (``Security.issuer_id``) with a count, the count
after every split since the count's date (splits are on the saved bars; a spin-off saved as one
leaves the count, ``splits.share_factor``, and so does a change of what the listed share stands
for, ``[listing_changes]``; an average is in the shares of its report's filing day)
and that times the close. The bars are read in groups of ``series_per_read`` series before the job's fenced write.

The run is one job (``company_size``) in the maintenance lane, enqueued only inside the idle
window (``long_prices.idle``): the frames daily within ``season_days`` after a quarter's end
and every ``weekly_days`` otherwise; the price facts once a series has newer bars than the last
computation began, at most every ``recompute_minutes``; only active series are computed, and a
saved close older than ``max_close_age_days`` is not read. Saving writes only changed rows.
"""
import json
import logging
import random
import re
import time
import tomllib
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from functools import cache
from itertools import islice
from statistics import median
from uuid import uuid4

from sqlalchemy import String, cast, func, select, text, tuple_, union_all
from sqlalchemy.dialects.postgresql import ARRAY, insert

from iirp.config import ROOT
from iirp.extensions import provided
from iirp.market.splits import share_factor
from iirp.messages import msg
from iirp.models import (
    ACTIVE,
    CollectionStrategy,
    CompanyShares,
    IssuerPredecessor,
    Job,
    LongPriceBar,
    LongPriceSeries,
    Security,
    SecXbrlFiling,
    StockSize,
    Subscription,
    has_split,
    now,
)

KIND = "company_size"
FRAMES = "https://data.sec.gov/api/xbrl/frames/"
COVER = "dei/EntityCommonStockSharesOutstanding/shares"
AVERAGES = {"diluted": "us-gaap/WeightedAverageNumberOfDilutedSharesOutstanding/shares",
            "basic": "us-gaap/WeightedAverageNumberOfSharesOutstandingBasic/shares"}
# Each series' newest bars, newest first: a backward range of the primary key per series, so a
# group of series reads only their last bars however long their history.
LATEST = text(
    "SELECT series.id, bar.session_date, bar.close, bar.volume"
    " FROM unnest(CAST(:ids AS varchar[])) AS series(id) CROSS JOIN LATERAL ("
    "  SELECT session_date, close, volume FROM long_price_bar WHERE cache_id = series.id"
    "  ORDER BY session_date DESC LIMIT :sessions) AS bar")
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
REPORTS = ("10-K", "10-Q", "20-F", "40-F", "10-K/A", "10-Q/A", "20-F/A", "40-F/A")
# A cover-page count in an inline XBRL report, and the context it is dated and classed by.
COVER_FACT = re.compile(r"<ix:nonFraction\b([^>]*\bname=\"dei:EntityCommonStockSharesOutstanding\"[^>]*)"
                        r">(.*?)</ix:nonFraction>", re.S | re.I)
ATTRIBUTE = re.compile(r'([\w:-]+)="([^"]*)"')
CONTEXT = re.compile(r"<xbrli:context\b[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</xbrli:context>", re.S | re.I)
# A context's dimensions: the axis and the member (a typed member's value), prefixes left out.
MEMBER = re.compile(r"<xbrldi:(?:explicit|typed)Member\b[^>]*\bdimension=\"(?:[\w.-]+:)?([\w.-]+)\""
                    r"[^>]*>(.*?)</xbrldi:", re.S | re.I)
INSTANT = re.compile(r"<xbrli:instant>\s*([\d-]+)\s*<", re.I)
IDENTIFIER = re.compile(r"<xbrli:identifier\b[^>]*>\s*(\d+)\s*<", re.I)
CLASS_AXIS = "StatementClassOfStockAxis"
# A report's count keeps the frames' count it replaced in these columns (``persist``).
FRAMES_COLUMNS = ("frames_shares", "frames_as_of", "frames_source", "frames_accession")
# A count this many times off the company's others is in the wrong unit: a thousand or more is a
# scaling error, and the largest share split of a large company was 50 for 1.
WRONG_UNIT, TELLING = 200, 3
# An instant frame holds facts dated within this many days of its quarter's end.
INSTANT_DAYS = 45
ASK_SECONDS = 60
_asked = [float("-inf")]


@cache
def config() -> dict:
    with (ROOT / "config/company-size.toml").open("rb") as source:
        return tomllib.load(source)


def _quarter_end(year, quarter):
    return date(year, 3 * quarter, 31 if quarter in (1, 4) else 30)


def _quarters(newest):
    """Calendar quarters (year, quarter) from the one holding ``newest`` back."""
    year, quarter = newest.year, (newest.month - 1) // 3 + 1
    while True:
        yield year, quarter
        year, quarter = (year, quarter - 1) if quarter > 1 else (year - 1, 4)


def frame_paths(day):
    """The frames a refresh on ``day`` reads, as (source, path), newest first in each source."""
    shares = config()["shares"]
    started = (q for q in _quarters(day + timedelta(days=INSTANT_DAYS))
               if _quarter_end(*q) - timedelta(days=INSTANT_DAYS) <= day)
    instants = list(islice(started, shares["cover_quarters"]))
    ended = (q for q in _quarters(day) if _quarter_end(*q) < day)
    durations = list(islice(ended, shares["average_quarters"]))
    paths = [("cover", f"{COVER}/CY{year}Q{quarter}I.json") for year, quarter in instants]
    for source, concept in AVERAGES.items():
        paths += [(source, f"{concept}/CY{year}Q{quarter}.json") for year, quarter in durations]
    return paths


def parse_frame(payload):
    """{CIK: (shares, date, accession)} from one frame; non-positive counts are left out."""
    import json

    data = json.loads(payload)
    found = {}
    for row in data.get("data", []):
        try:
            cik, value, day = str(int(row["cik"])).zfill(10), Decimal(str(row["val"])), row["end"]
            date.fromisoformat(day)
        except (KeyError, TypeError, ValueError, ArithmeticError):
            continue
        if value > 0 and value == value.to_integral_value():
            found[cik] = (int(value), day, row.get("accn"))
    return found


def believable(count, others):
    """Whether a filed share count is in the unit of the company's ``others`` (itself included):
    within ``WRONG_UNIT`` times their median. Some reports state the count in thousands or
    millions scaled once more, or that of a shell before its listing (1 or 100 shares). With
    fewer than ``TELLING`` counts nothing tells which one is off."""
    return len(others) < TELLING or median(others) / WRONG_UNIT < count < median(others) * WRONG_UNIT


def choose(frames):
    """Each company's count from parsed frames [(source, {CIK: fact})], newest first per source:
    the newest cover-page count, else the newest diluted, else the newest basic average; a count
    in another unit than the company's others is not used (``believable``)."""
    chosen, counts = {}, defaultdict(list)
    for _, facts in frames:
        for cik, (shares, _, _) in facts.items():
            counts[cik].append(shares)
    for source in ("cover", *AVERAGES):
        for kind, facts in frames:
            if kind != source:
                continue
            for cik, (shares, day, accession) in facts.items():
                if not believable(shares, counts[cik]):
                    continue
                held = chosen.get(cik)
                if held is None or (held["source"] == source and day > held["as_of"]):
                    chosen[cik] = {"shares": shares, "as_of": day, "source": source,
                                   "accession": accession}
    return chosen


def _number(text, attributes):
    """An inline XBRL number: its shown text read by its ``format``, times 10 ** ``scale``;
    None when it cannot be read."""
    shown = re.sub(r"<[^>]+>", "", text).strip()
    form = attributes.get("format", "")
    if "zero" in form or shown in ("", "-", "\u2014", "&#8212;") or (
            "numwords" in form and shown.lower() in ("no", "none", "zero", "nil")):
        return 0
    shown = shown.replace(" ", "").replace("\u00a0", "")
    shown = (shown.replace(".", "").replace(",", ".") if "comma-decimal" in form
             else shown.replace(",", ""))
    try:
        return Decimal(shown) * Decimal(10) ** int(attributes.get("scale") or 0)
    except (ArithmeticError, ValueError):
        return None


def cover_counts(document):
    """{context: (dimensions, count, day, CIK)} of a report's cover-page counts: the context's
    dimensions as (axis, member) local names, none for a count filed without one, and the CIK
    the context names (None without one)."""
    contexts = {}
    for name, body in CONTEXT.findall(document):
        instant, entity = INSTANT.search(body), IDENTIFIER.search(body)
        dimensions = tuple((axis, re.sub(r"<[^>]+>|\s", "", member).rpartition(":")[2])
                           for axis, member in MEMBER.findall(body))
        contexts[name] = (dimensions, instant.group(1) if instant else None,
                          entity.group(1) if entity else None)
    counts = {}
    for raw, shown in COVER_FACT.findall(document):
        attributes = dict(ATTRIBUTE.findall(raw))
        dimensions, day, entity = contexts.get(attributes.get("contextRef"), ((), None, None))
        if day:
            counts[attributes["contextRef"]] = (dimensions, _number(shown, attributes), day, entity)
    return counts


def class_count(document, weights, read=cover_counts):
    """(count, day) from a report's newest cover-page counts (``read`` from ``document``): each
    class's count times its weight, summed; None when a count has no class or a class has no
    weight."""
    counts = [(dimensions[0][1] if len(dimensions) == 1 else None, count, day)
              for dimensions, count, day, _ in read(document).values()]
    if not counts:
        return None
    day = max(day for _, _, day in counts)
    newest = [(member, count) for member, count, when in counts if when == day]
    if any(member not in weights or count is None for member, count in newest):
        return None
    total = sum(Decimal(str(weights[member])) * count for member, count in newest)
    return int(total.to_integral_value()), day


def own_count(document, cik):
    """(count, day) of a company's newest cover-page count in a report: the one filed without a
    dimension for its CIK (a combined report also counts its co-registrants', each with a
    dimension), else that of its only share class with shares; None when there is none, or
    several that differ."""
    facts = [(dimensions, count, day)
             for dimensions, count, day, entity in cover_counts(document).values()
             if count is not None and (entity is None or int(entity) == int(cik))]
    if not facts:
        return None
    day = max(day for _, _, day in facts)
    newest = [(dimensions, count) for dimensions, count, when in facts if when == day]
    found = {count for dimensions, count in newest if not dimensions}
    if not found:
        found = {count for dimensions, count in newest
                 if count > 0 and len(dimensions) == 1 and dimensions[0][0] == CLASS_AXIS}
    if len(found) != 1:
        return None
    return int(found.pop()), day


def latest_report(submissions):
    """(accession, primary document, form) of a company's newest annual or quarterly report."""
    recent = json.loads(submissions).get("filings", {}).get("recent", {})
    for form, accession, document in zip(recent.get("form", []), recent.get("accessionNumber", []),
                                         recent.get("primaryDocument", [])):
        if form in REPORTS and document:
            return accession, document, form
    return None


def _get(fetch_sec, url):
    """A document from SEC, or None for a 404 (one not built yet); other errors are raised."""
    import httpx

    try:
        payload = fetch_sec(url)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        return None
    return payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload


def _report_url(cik, accession, document):
    return ARCHIVES.format(cik=int(cik), accession=accession.replace("-", ""), document=document)


def share_classes(document, cik):
    """The share classes with shares on a report's newest cover-page counts of a company."""
    counts = [(dimensions, count, day)
              for dimensions, count, day, entity in cover_counts(document).values()
              if count and (entity is None or int(entity) == int(cik))]
    newest = max((day for _, _, day in counts), default=None)
    return sorted({dimensions[0][1] for dimensions, _, day in counts
                   if day == newest and len(dimensions) == 1 and dimensions[0][0] == CLASS_AXIS})


def read_report(cik, held, saved, fetch_sec):
    """(fact, form, classes) from a company's newest report: its count on the cover page
    (``own_count``) as a ``choose`` fact when that report is not the one ``held`` counts and
    the count is newer, ``saved`` when the report was read before (no request more), else
    None; the report's form; and its share classes with shares when it has several."""
    submissions = _get(fetch_sec, SUBMISSIONS.format(cik=cik))
    report = submissions and latest_report(submissions)
    if not report:
        return None, None, []
    accession, document, form = report
    if held and held["accession"] == accession:
        return None, form, []
    if saved and saved["accession"] == accession:
        return saved, form, []
    document = _get(fetch_sec, _report_url(cik, accession, document))
    found = document and own_count(document, cik)
    if not found:
        classes = share_classes(document, cik) if document else []
        return None, form, classes if len(classes) > 1 else []
    if held and found[1] <= held["as_of"]:
        return None, form, []
    return ({"shares": found[0], "as_of": found[1], "source": "report", "accession": accession},
            form, [])


def unregistered(target, chosen, forms, classes):
    """What the tables lack, for a person to add: {"depositary": {CIK: form}} of the companies
    whose newest report is a foreign issuer's annual report (20-F, 40-F; a listed code may be
    a depositary share) while none of their codes is in ``[listed_shares]``; {"classes": {CIK:
    [class]}} of those whose report counts several classes with shares; and {"averaged":
    [CIK]} of those counted from a weighted average (their cover page counts by class)."""
    listed = config().get("listed_shares", {})
    codes = defaultdict(set)
    for fact in target.get("prices", []):
        if fact["cik"]:
            codes[fact["cik"]].add(fact["symbol"])
    foreign = {cik: form for cik, form in forms.items()
               if form and form.split("/")[0] in ("20-F", "40-F") and not codes[cik] & set(listed)}
    averaged = sorted(cik for cik in set(codes) - set(config().get("classes", {}))
                      if chosen.get(cik, {}).get("source") in AVERAGES)
    return {"depositary": foreign, "classes": classes, "averaged": averaged}


def current(chosen, cik, day):
    """Whether a company's chosen count is at most ``report_after_days`` old on ``day``."""
    oldest = date.fromisoformat(day) - timedelta(days=config()["shares"]["report_after_days"])
    return cik in chosen and chosen[cik]["as_of"] >= str(oldest)


def lagging(chosen, target):
    """The companies of the target's series (none in ``[classes]``) whose chosen count is not
    ``current``."""
    ciks = {fact["cik"] for fact in target.get("prices", []) if fact["cik"]}
    return sorted(cik for cik in ciks - set(config().get("classes", {}))
                  if not current(chosen, cik, target["day"]))


def in_turn(ciks, chosen, day):
    """The order ``day``'s run looks companies up in: those without any count first, the rest in
    an order of that day's own, so that over the days each has its turn."""
    order = list(ciks)
    random.Random(day).shuffle(order)
    return sorted(order, key=lambda cik: cik in chosen)


def read_classes(cik, weights, fetch_sec):
    """A company's count summed over its share classes (``class_count``) from its newest
    report, as a ``choose`` fact; None when SEC has none or a class is not weighted."""
    submissions = _get(fetch_sec, SUBMISSIONS.format(cik=cik))
    report = submissions and latest_report(submissions)
    if not report:
        return None
    accession, document, _ = report
    document = _get(fetch_sec, _report_url(cik, accession, document))
    found = document and class_count(document, weights)
    if not found:
        return None
    return {"shares": found[0], "as_of": found[1], "source": "classes", "accession": accession}


def per_listed_share(symbol):
    """How many of its company's counted shares one share of a listed code stands for."""
    return Decimal(str(config().get("listed_shares", {}).get(symbol, 1)))


def listing_changes(symbol):
    """The days whose saved split left the count of a listed code's company."""
    return config().get("listing_changes", {}).get(symbol, ())


def fetch(target, fetch_sec):
    """The job's operation: read the target's frames, then the reports of the companies counted
    by class that have no ``current`` cover-page count (one may have filed a single count before
    it had two classes) and of those whose count lags (``lagging``), until ``report_seconds``
    have passed; a frame or report SEC has not built is skipped."""
    import httpx

    started, frames, read = time.monotonic(), [], {}
    for source, path in target.get("frames", []):
        try:
            facts = parse_frame(fetch_sec(FRAMES + path))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            read[path] = None
            continue
        frames.append((source, facts))
        read[path] = len(facts)
    chosen, classes, reports = choose(frames), {}, {}
    for cik in target.get("classes", []):
        held = chosen.get(cik)
        if held and held["source"] == "cover" and current(chosen, cik, target["day"]):
            continue
        fact = read_classes(cik, config()["classes"][cik], fetch_sec)
        classes[cik] = fact["shares"] if fact else None
        if fact and not (held and held["source"] == "cover" and held["as_of"] >= fact["as_of"]):
            chosen[cik] = fact
    forms, several, replaced = {}, {}, {}
    left = 0
    behind = lagging(chosen, target) if frames else []
    for cik in in_turn(behind, chosen, target.get("day")):
        held, saved = chosen.get(cik), target.get("saved", {}).get(cik)
        if time.monotonic() - started >= config()["shares"]["report_seconds"]:
            left += 1
            if saved and not (held and held["as_of"] >= saved["as_of"]):
                replaced[cik], chosen[cik] = held, saved
            continue
        fact, forms[cik], found = read_report(cik, held, saved, fetch_sec)
        reports[cik] = fact["as_of"] if fact else None
        if found:
            several[cik] = found
        if fact:
            # The frames' count the report's replaces, kept for guests (``persist``).
            replaced[cik] = chosen.get(cik)
            chosen[cik] = fact
    return {"shares": chosen, "frames": read, "classes": classes, "reports": reports,
            "reports_left": left, "replaced": replaced,
            "unregistered": unregistered(target, chosen, forms, several) if frames else {},
            "prices": target.get("prices", []), "identity": target.get("identity")}


def price_facts(s, at=None):
    """[{symbol, cik, close, close_on, dollar_volume, splits}] for every series that has bars;
    ``splits`` lists the (day, ratio) of its splits within the shares' age limit."""
    at = at or now()
    settings = config()["refresh"]
    sessions, group = settings["dollar_volume_sessions"], settings["series_per_read"]
    series = s.execute(select(LongPriceSeries.id, LongPriceSeries.symbol, Security.issuer_id)
                       .join(Security, Security.id == LongPriceSeries.security_id)
                       .where(Security.instrument != "INDEX", LongPriceSeries.active.is_(True),
                              LongPriceSeries.end_date.is_not(None))
                       .order_by(LongPriceSeries.symbol)).all()
    oldest_split = at.date() - timedelta(days=config()["shares"]["max_age_days"])
    facts = []
    for start in range(0, len(series), group):
        chunk = {row.id: row for row in series[start:start + group]}
        bars = defaultdict(list)
        for cache_id, day, close, volume in s.execute(LATEST, {"ids": list(chunk), "sessions": sessions}):
            bars[cache_id].insert(0, (day, close, volume))
        splits = defaultdict(list)
        for cache_id, day, ratio in s.execute(
                select(LongPriceBar.cache_id, LongPriceBar.session_date, LongPriceBar.splits)
                .where(has_split(LongPriceBar), LongPriceBar.cache_id.in_(list(chunk)),
                       LongPriceBar.session_date > oldest_split)):
            splits[cache_id].append((str(day), str(ratio)))
        for cache_id, rows in bars.items():
            day, close, _ = rows[-1]
            traded = [(c, v) for _, c, v in rows if v is not None and c is not None]
            dollar = (sum(c * v for c, v in traded) / sessions
                      if len(traded) == sessions else None)
            facts.append({"symbol": chunk[cache_id].symbol, "cik": chunk[cache_id].issuer_id,
                          "close": str(close), "close_on": str(day),
                          "dollar_volume": None if dollar is None else str(round(dollar, 2)),
                          "splits": sorted(splits[cache_id])})
    return facts


def prepared(s, at=None):
    """What a run reads before its requests: the price facts (``price_facts``), the saved counts
    read from a report (``saved``) of their companies, and what does not fit among the saved
    companies and counts (``iirp.market.identity``)."""
    from iirp.market import identity

    prices = price_facts(s, at)
    ciks = sorted({fact["cik"] for fact in prices if fact["cik"]})
    saved = {row.cik: {"shares": int(row.shares), "as_of": str(row.as_of), "source": row.source,
                       "accession": row.accession}
             for row in s.scalars(select(CompanyShares).where(CompanyShares.cik.in_(ciks),
                                                              CompanyShares.source == "report"))}
    return {"prices": prices, "saved": saved, "identity": identity.checked(s, prices, at or now())}


def _filed(s, counts):
    """{CIK: filing date} of the averages among ``counts`` whose report's facts are kept."""
    keys = [(row.cik, row.accession) for row in counts if row.source in AVERAGES and row.accession]
    if not keys:
        return {}
    return dict(s.execute(select(SecXbrlFiling.cik, SecXbrlFiling.filed).where(
        tuple_(SecXbrlFiling.cik, SecXbrlFiling.accession).in_(keys))).all())


def stock_size(fact, shares, at, filed=None):
    """A ``StockSize`` row's values from a price fact and its company's saved count. ``filed``:
    the day the count's report was filed, when known. A quarter's average is stated in the shares
    of that day: a split between the quarter's end and the filing is in it already."""
    usable = shares is not None and (
        at.date() - shares.as_of).days <= config()["shares"]["max_age_days"]
    count = None
    if usable:
        count = Decimal(shares.shares)
        stated = max(shares.as_of, filed) if filed and shares.source in AVERAGES else shares.as_of
        listing = listing_changes(fact["symbol"])
        for day, ratio in fact["splits"]:
            if day > str(stated) and day not in listing:
                count *= share_factor(Decimal(ratio))
        count = (count / per_listed_share(fact["symbol"])).to_integral_value()
    close = Decimal(fact["close"])
    return {"symbol": fact["symbol"], "cik": fact["cik"], "close": close,
            "close_on": date.fromisoformat(fact["close_on"]),
            "dollar_volume": None if fact["dollar_volume"] is None else Decimal(fact["dollar_volume"]),
            "shares": count, "shares_source": shares.source if usable else None,
            "shares_as_of": shares.as_of if usable else None,
            "market_cap": None if count is None else round(count * close, 2)}


def saved_counts(s, ciks):
    """{CIK: CompanyShares} of these companies. One that replaced another under a new CIK
    (``iirp.market.predecessors``) and has no count yet, none of its own reports being filed,
    has the count of the company it replaced."""
    ciks, old = sorted(set(ciks)), IssuerPredecessor.predecessor_id
    wanted = select(func.unnest(cast(ciks, ARRAY(String)))).union_all(
        select(old).where(IssuerPredecessor.successor_id.in_(ciks)))
    # One statement: every page with a market cap reads this, most companies replaced none.
    counts, inherited = {}, {}
    for row, successor in s.execute(
            select(CompanyShares, IssuerPredecessor.successor_id)
            .outerjoin(IssuerPredecessor, old == CompanyShares.cik)
            .where(CompanyShares.cik.in_(wanted)).order_by(IssuerPredecessor.effective_date)):
        counts[row.cik] = row
        if successor:
            inherited[successor] = row
    return {cik: row for cik in ciks if (row := counts.get(cik) or inherited.get(cik))}


def sizes(s, prices, at):
    """``stock_size`` of each price fact with its company's saved count."""
    saved = saved_counts(s, {fact["cik"] for fact in prices if fact["cik"]})
    filed = _filed(s, saved.values())
    return [stock_size(fact, count, at, filed.get(count.cik) if count else None)
            for fact in prices for count in (saved.get(fact["cik"]),)]


def _upsert(s, model, key, rows, at):
    """Insert or update ``rows``; only rows whose values change are written. Returns that count."""
    if not rows:
        return 0
    table = model.__table__
    columns = [name for name in rows[0] if name != key]
    stamp = "updated_at" if "updated_at" in table.c else "computed_at"
    statement = insert(model).values([{**row, stamp: at} for row in rows])
    changed = tuple_(*(table.c[name] for name in columns)).is_distinct_from(
        tuple_(*(statement.excluded[name] for name in columns)))
    # The rows inserted or changed come back; an unchanged row is neither.
    written = s.execute(statement.on_conflict_do_update(
        index_elements=[key], set_={name: statement.excluded[name] for name in [*columns, stamp]},
        where=changed).returning(table.c[key]))
    return len(written.all())


def _frames_count(fact, row):
    """The ``frames_*`` values of a count read from a report: the frames' count it replaced in
    this run (``fact``), else the frames' count saved before (``row``); all None without one."""
    if fact is None and row is not None:
        fact = ({"shares": row.frames_shares, "as_of": row.frames_as_of,
                 "source": row.frames_source, "accession": row.frames_accession}
                if row.source == "report" else
                {"shares": row.shares, "as_of": row.as_of, "source": row.source,
                 "accession": row.accession})
    if fact is None or fact["shares"] is None:
        return dict.fromkeys(FRAMES_COLUMNS)
    return {"frames_shares": fact["shares"], "frames_as_of": date.fromisoformat(str(fact["as_of"])),
            "frames_source": fact["source"], "frames_accession": fact["accession"]}


def persist(s, response, at=None):
    """Save the counts, then each series' values; inside the job's fenced transaction.

    A count read from a report keeps beside it the frames' count it replaced (``frames_*``):
    reports are read only for the companies of long-term series, so a guest reads the frames'
    count of a company whose only series are kept for the owner (``lookup``)."""
    at = at or now()
    found, replaced = response.get("shares", {}), response.get("replaced", {})
    reported = sorted(cik for cik, fact in found.items() if fact["source"] == "report")
    before = {row.cik: row for row in s.scalars(select(CompanyShares).where(
        CompanyShares.cik.in_(reported)))} if reported else {}
    counts = [{"cik": cik, "shares": fact["shares"], "as_of": date.fromisoformat(fact["as_of"]),
               "source": fact["source"], "accession": fact["accession"],
               **(_frames_count(replaced.get(cik), before.get(cik)) if fact["source"] == "report"
                  else dict.fromkeys(FRAMES_COLUMNS))}
              for cik, fact in sorted(found.items())]
    written = sum(_upsert(s, CompanyShares, "cik", counts[start:start + 1000], at)
                  for start in range(0, len(counts), 1000))
    prices = response.get("prices", [])
    rows = sizes(s, prices, at)
    sized = _upsert(s, StockSize, "symbol", rows, at)
    readers = {reader.key: _told(s, reader, rows, at) if rows else None
               for reader in provided("COMPANY_SIZES")}
    missing = sorted(path for path, count in response.get("frames", {}).items() if count is None)
    return {"companies": len(counts), "shares_written": written, "series": len(rows),
            "series_written": sized, "with_market_cap": sum(row["market_cap"] is not None for row in rows),
            "frames_missing": missing, "classes": response.get("classes", {}),
            "reports": response.get("reports", {}), "reports_left": response.get("reports_left", 0),
            "unregistered": response.get("unregistered", {}),
            "identity": response.get("identity"), **readers}


def _told(s, reader, rows, at):
    """What an optional feature did with these values (``COMPANY_SIZES``). Its failure is logged
    and leaves the feature's data as it was; the sizes saved above are kept."""
    try:
        with s.begin_nested():
            return reader.read(s, rows, at)
    except Exception as exc:
        logging.warning("company sizes reader failed key=%s type=%s %s", reader.key,
                        type(exc).__name__, exc)
        return "failed:" + type(exc).__name__


def _season(day):
    """Whether ``day`` is within ``season_days`` after a calendar quarter's end."""
    year, quarter = next(_quarters(day))
    previous = _quarter_end(year, quarter - 1) if quarter > 1 else date(year - 1, 12, 31)
    return (day - previous).days <= config()["refresh"]["season_days"]


def _last_run(s, *, frames):
    """(created, finished) of the newest finished run (one that read frames, when ``frames``).

    Asked every minute in the idle window. Each finished status is read newest first along
    ``ix_job_kind_status_finished`` and stops at its first match, so the read does not grow
    with the runs the job table keeps; one sort over both statuses would read every run.
    """
    newest = []
    for status in ("SUCCEEDED", "PARTIAL"):
        query = select(Job.created_at, Job.finished_at).where(Job.kind == KIND, Job.status == status)
        if frames:
            query = query.where(Job.target["fetch"].as_boolean().is_(True))
        newest.append(query.order_by(Job.finished_at.desc()).limit(1))
    found = union_all(*newest).subquery()
    return s.execute(select(found.c.created_at, found.c.finished_at)
                     .order_by(found.c.finished_at.desc()).limit(1)).first() or (None, None)


def _failed_lately(s, at):
    """Whether a run that read frames failed within the last ``recompute_minutes``."""
    failed = s.scalar(select(Job.finished_at).where(
        Job.kind == KIND, Job.status == "FAILED", Job.finished_at.is_not(None),
        Job.target["fetch"].as_boolean().is_(True)).order_by(Job.finished_at.desc()).limit(1))
    return failed is not None and at - failed < timedelta(
        minutes=config()["refresh"]["recompute_minutes"])


def due(s, at):
    """(read frames, compute prices) for a run now; both False when nothing is due."""
    from iirp.jobs.providers import sec_configured

    settings = config()["refresh"]
    policy = s.get(CollectionStrategy, "sec")
    last_frames = _last_run(s, frames=True)[1]
    every = timedelta(days=1 if _season(at.date()) else settings["weekly_days"])
    # An hour's slack keeps a daily run at about the same time of the evening.
    frames = bool(policy and policy.enabled and sec_configured()) and (
        last_frames is None or at - last_frames >= every - timedelta(hours=1))
    # The values do not wait for a source that could not be read: it is asked again later.
    frames = frames and not _failed_lately(s, at)
    # Bars fetched after the last run began are not in its values.
    newest = s.scalar(select(func.max(LongPriceSeries.fetched_at)))
    began, ended = _last_run(s, frames=False)
    prices = newest is not None and (began is None or (
        newest > began and at - ended >= timedelta(minutes=settings["recompute_minutes"])))
    return frames, prices or frames


def schedule(s, at=None):
    """Enqueue one run inside the idle window when one is due and none is active."""
    from iirp.market.long_prices import idle
    from iirp.market.yahoo import digest

    at = at or now()
    # The scheduler ticks every two seconds; this asks at most once a minute.
    if not idle(at) or time.monotonic() - _asked[0] < ASK_SECONDS:
        return None
    _asked[0] = time.monotonic()
    if not s.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"),
                    {"key": int(digest([KIND])[:15], 16)}):
        return None
    if s.scalar(select(Job.id).where(Job.kind == KIND, Job.status.in_(ACTIVE)).limit(1)):
        return None
    frames, prices = due(s, at)
    if not prices:
        return None
    target = {"fetch": frames, "frames": frame_paths(at.date()) if frames else [],
              "classes": sorted(config().get("classes", {})) if frames else [],
              "day": str(at.date())}
    job = Job(kind=KIND, title=msg("job.title.company_size"), target=target,
              idempotency_key=digest([KIND, target, str(uuid4())]), trigger="automatic",
              priority=50, progress_total=1)
    s.add(job)
    s.flush()
    s.add(Subscription(job_id=job.id, source="automatic"))
    return job


def lookup(s, *, symbols=(), ciks=(), at=None):
    """Saved facts for these codes and companies: ({symbol: StockSize}, {CIK: CompanyShares});
    two primary-key reads (``saved_counts``). A count older than ``max_age_days`` and a close older than
    ``max_close_age_days`` (a series that stopped updating) are left out, and for a guest the
    facts of a series kept only for the owner (``long_prices.owner_only``) and the counts read
    for one from a report (``_guest_counts``)."""
    from iirp.access import for_guest
    from iirp.market.long_prices import owner_only

    day = (at or now()).date()
    recent = day - timedelta(days=config()["refresh"]["max_close_age_days"])
    stocks = {row.symbol: row for row in s.scalars(select(StockSize).where(
        StockSize.symbol.in_(sorted(set(symbols))), StockSize.close_on >= recent))} if symbols else {}
    if stocks and for_guest():
        hidden = owner_only(s, stocks)
        stocks = {symbol: row for symbol, row in stocks.items() if symbol.upper() not in hidden}
    oldest = day - timedelta(days=config()["shares"]["max_age_days"])
    shares = saved_counts(s, ciks) if ciks else {}
    if shares and for_guest():
        shares = _guest_counts(s, shares)
    return stocks, {cik: row for cik, row in shares.items() if row.as_of >= oldest}


def _guest_counts(s, shares):
    """The counts a guest reads: a count read from a report (only the companies of long-term
    series have one) for a company with a series kept anyway, else the frames' count it
    replaced (``persist``), or none."""
    from iirp.market.long_prices import owner_only

    reported = sorted(cik for cik, row in shares.items() if row.source == "report")
    if not reported:
        return shares
    # The series ``price_facts`` reads, by company; one not kept only for the owner keeps
    # the report's count.
    series = s.execute(select(LongPriceSeries.symbol, Security.issuer_id)
                       .join(Security, Security.id == LongPriceSeries.security_id)
                       .where(Security.issuer_id.in_(reported), Security.instrument != "INDEX",
                              LongPriceSeries.active.is_(True),
                              LongPriceSeries.end_date.is_not(None))).all()
    hidden = owner_only(s, [symbol for symbol, _ in series])
    public = {cik for symbol, cik in series if symbol.upper() not in hidden}
    shown = {cik: row for cik, row in shares.items() if cik in public or row.source != "report"}
    for cik in set(reported) - public:
        row = shares[cik]
        if row.frames_shares is not None:
            shown[cik] = CompanyShares(cik=cik, shares=row.frames_shares, as_of=row.frames_as_of,
                                       source=row.frames_source, accession=row.frames_accession,
                                       updated_at=row.updated_at)
    return shown


def size_view(stock, shares, trade_price=None, symbol=None):
    """The size facts a list shows for one company: from its series' saved close when there is
    one (``basis`` "close"), else its count in shares of ``symbol`` (``per_listed_share``) times
    a trade's price (``basis`` "trade_price"); each value None when it cannot be computed.
    ``shares`` is the share count the cap uses."""
    if stock is not None:
        return {"market_cap": stock.market_cap, "price": stock.close, "price_on": stock.close_on,
                "dollar_volume": stock.dollar_volume, "basis": "close", "shares": stock.shares,
                "shares_source": stock.shares_source, "shares_as_of": stock.shares_as_of}
    price = Decimal(trade_price) if trade_price is not None else None
    count = None if shares is None else (Decimal(shares.shares) / per_listed_share(
        (symbol or "").upper().replace(".", "-"))).to_integral_value()
    cap = round(count * price, 2) if count is not None and price else None
    return {"market_cap": cap, "price": price, "price_on": None, "dollar_volume": None,
            "basis": "trade_price" if price is not None else None,
            "shares": count,
            "shares_source": shares.source if shares is not None else None,
            "shares_as_of": shares.as_of if shares is not None else None}


def presets():
    """The values each size filter starts from when switched on (``[filters]``)."""
    values = config()["filters"]
    return {"market_cap": values["market_cap"], "market_cap_steps": values["market_cap_steps"],
            "price": values["price"], "dollar_volume": values["dollar_volume"],
            "dollar_volume_steps": values["dollar_volume_steps"]}

