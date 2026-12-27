"""What the checkup reads from a company's SEC company facts (``data.sec.gov/api/xbrl/companyfacts``).

Only US GAAP values in US dollars (shares for share counts) from annual and quarterly reports
(``FORMS``) are read; a company filing only IFRS values is told apart (``ifrs``).

Flows (revenue, cost of revenue, gross profit, net income, operating cash flow): a period keeps
the value of its own report or that report's amendment, not the comparison figure of a report a
year later (``_flow``), which may leave out a business sold since. Quarters are a three-month
value as filed, else the difference of two year-to-date values with the same start that are a
quarter apart (the fourth quarter is the year less nine months, both counted one way:
``_rest``). The trailing twelve months are a year as filed, or the year before and this year to
date less the same months of last year, or four consecutive quarters, whichever ends last. Several tags of one
flow are merged in their order (``TAGS``): a quarter takes the first tag that has it, a trailing
year the tag with the newest end. Gross profit is the tag where filed, else revenue less cost
of revenue for the same twelve months.

Instants keep the latest filed value: total assets and equity (``_equity``) at the newest balance
sheet date, and total assets about a year earlier (for average assets). Shares: the cover-page
count of each report (``dei:EntityCommonStockSharesOutstanding``); a company that counts its
classes apart has no such fact, or none since it began to (``COVER_ENDED``), and uses the weighted
average diluted shares of each quarter (a year's average stands for its fourth quarter). A count
filed at another scale than those beside it (in thousands, or a thousand times too high) is read at
theirs, and a shell's count before the company took over its listing is left out (``_same_scale``).
Counts are otherwise as filed; splits are taken out where the counts are compared, from the day
each count's shares are those of (``basis``): a cover's own date, which can follow a split its
quarter ended before; an average's filing date, as statements filed after a split restate the
averages they show.

The rules follow the tilt study's construction (Sloan 1996 accruals, Novy-Marx 2013 gross
profitability, Piotroski 2000 profitability and leverage).
"""

from dataclasses import dataclass, replace
from datetime import date, timedelta

FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A", "10-KT", "10-KT/A", "10-QT", "10-QT/A",
         "20-F", "20-F/A", "40-F", "40-F/A"}
TAGS = {
    "revenue": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"),
    "cost": ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold",
             "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization"),
    "gross_profit": ("GrossProfit",),
    "net_income": ("NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic",
                   "ProfitLoss"),
    "cfo": ("NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
    "assets": ("Assets",),
    "equity": ("StockholdersEquity",
               "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
}
# Flows that only add up through a year, so nine months are less than the year.
GROWING = {tag for name in ("revenue", "cost", "gross_profit") for tag in TAGS[name]}
COVER = "EntityCommonStockSharesOutstanding"
AVERAGE = "WeightedAverageNumberOfDilutedSharesOutstanding"
# A quarter is 12 to 17 weeks (retailers' 52/53-week years have a 16-week quarter).
QUARTER = range(80, 122)
NINE_MONTHS = range(240, 300)
YEAR = range(350, 381)
# A period's own report and its amendments are filed this soon after its end; its figures for
# comparison come with the reports of a year later.
OWN = timedelta(days=350)
# Charts show this many quarters (five years).
HISTORY = 20
# Two counts this many times apart are not at the same scale: splits stay well within it
# (Netflix's 7 for 1 and 10 for 1 make 70).
FAR = 200
# A count lowered to its neighbours' scale is still a listed company's.
LEAST_SHARES = 1_000_000
# Raised when the values read from the same file change: companies read before are read again.
READING = 5
# Averages this much newer than the last cover count: the company counts its classes apart since.
COVER_ENDED = timedelta(days=200)
# An instant this close to a target date counts as at it.
NEAR = timedelta(days=45)


@dataclass(frozen=True)
class Fact:
    start: date | None
    end: date
    value: float
    filed: date
    annual: bool = False
    # A flow's first and last filed values of the period (``_flow``).
    first: float | None = None
    later: float | None = None


def _reported(doc: dict, taxonomy: str, tag: str, unit: str) -> list[Fact]:
    """Every value of annual and quarterly reports, in the order filed."""
    items = doc.get("facts", {}).get(taxonomy, {}).get(tag, {}).get("units", {}).get(unit, [])
    found = []
    for item in items:
        if item.get("form") not in FORMS:
            continue
        try:
            start = date.fromisoformat(item["start"]) if item.get("start") else None
            fact = Fact(start, date.fromisoformat(item["end"]), float(item["val"]),
                        date.fromisoformat(item["filed"]), not item["form"].startswith("10-Q"))
        except (KeyError, TypeError, ValueError):
            continue
        found.append(fact)
    return sorted(found, key=lambda fact: fact.filed)


def continued(doc: dict, earlier: dict, since: date) -> dict:
    """A company's facts with those of the registrant it replaced on ``since`` (a new holding
    company files under a new number, its history stays under the old one). ``doc`` as it is when
    the company has reports of its own from before: the other is then a company it took over."""
    def filed(facts):
        return [item.get("filed", "") for tags in facts.values() for tag in tags.values()
                for items in tag.get("units", {}).values() for item in items]

    own = doc.get("facts", {})
    if min(filed(own), default="") < (since - timedelta(days=30)).isoformat():
        return doc
    facts: dict[str, dict] = {}
    for source in (earlier.get("facts", {}), own):
        for taxonomy, tags in source.items():
            for tag, body in tags.items():
                units = facts.setdefault(taxonomy, {}).setdefault(tag, {"units": {}})["units"]
                for unit, items in body.get("units", {}).items():
                    units.setdefault(unit, []).extend(items)
    return {**doc, "facts": facts}


def _facts(doc: dict, taxonomy: str, tag: str, unit: str) -> list[Fact]:
    """One value per period, the latest filed."""
    kept: dict[tuple, Fact] = {}
    for fact in _reported(doc, taxonomy, tag, unit):
        key = (fact.start, fact.end)
        if key not in kept or fact.filed > kept[key].filed:
            kept[key] = fact
    return sorted(kept.values(), key=lambda fact: (fact.end, fact.start or fact.end))


def _days(fact: Fact) -> int:
    return (fact.end - fact.start).days + 1 if fact.start else 0


def _flow(doc: dict, tag: str) -> list[Fact]:
    """A flow's periods, each as its own report gave it (its amendments included): the latest
    filing within ``OWN`` of the period's end, else the first. A later report's comparison figure
    can leave out a business sold since, or be of another period filed under this one's dates.
    ``later`` keeps that figure, ``first`` the first filing's."""
    kept: dict[tuple, list[Fact]] = {}
    for fact in _reported(doc, "us-gaap", tag, "USD"):
        if fact.start:
            kept.setdefault((fact.start, fact.end), []).append(fact)
    found = []
    for versions in kept.values():
        if _days(versions[0]) in YEAR:
            versions = [fact for fact in versions if fact.annual] or versions
        own = ([fact for fact in versions if fact.filed <= fact.end + OWN] or versions[:1])[-1]
        # Nothing, reported by the shell a company took over the listing of: the company's own.
        chosen = own if own.value else versions[-1]
        found.append(replace(chosen, first=versions[0].value, later=versions[-1].value))
    found.sort(key=lambda fact: (fact.end, fact.start))
    return _whole_years(found) if tag in GROWING else found


def _whole_years(facts: list[Fact]) -> list[Fact]:
    """A year's value filed under the dates of its last three months in an annual report: left
    out beside the year's own, else (above the nine months before it) read as the year's."""
    result = []
    for fact in facts:
        if fact.annual and _days(fact) in QUARTER:
            year = next((item for item in facts if _days(item) in YEAR
                         and item.end == fact.end), None)
            before = next((item for item in facts if _days(item) in NINE_MONTHS
                           and abs((fact.start - item.end).days) <= 7), None)
            if year and year.value == fact.value:
                continue
            if before and not year and 0 < before.value < fact.value:
                fact = replace(fact, start=before.start)
        result.append(fact)
    return result


def _rest(whole: Fact, part: Fact, direct: float | None = None) -> float:
    """``whole`` less ``part``, the start of the same period, both counted one way. A company
    that sells a business or changes its accounting restates one before the other: the year in
    its annual report, last year's nine months only a year after they were first filed. Of the
    pairs of versions filed, the one whose difference is nearest the value filed for the rest
    itself (``direct``, see ``_direct``), else nearest that version's own pace."""
    share = (whole.end - part.end).days / _days(part)
    pairs = [(whole.value - part.value, part.value), (whole.value - part.later, part.later),
             (whole.later - part.later, part.later)]
    return min(pairs, key=lambda pair: abs(pair[0] - (
        pair[1] * share if direct is None else direct)))[0]


def _direct(facts: list[Fact], whole: Fact) -> float | None:
    """The three months ending with ``whole`` as filed; None also when that is the value of the
    whole, filed under the quarter's dates."""
    value = next((fact.value for fact in facts
                  if fact.end == whole.end and _days(fact) in QUARTER), None)
    alike = value is not None and abs(value - whole.value) <= abs(whole.value) / 100
    return None if alike else value


def quarters(facts: list[Fact]) -> dict[date, tuple[float, date]]:
    """Discrete quarters by end: (value, filing date of the newest value used).

    A three-month value as filed, else the difference of a year's values to date (same start).
    """
    found: dict[date, tuple[float, date]] = {}
    by_start: dict[date, list[Fact]] = {}
    for fact in facts:
        if fact.start:
            by_start.setdefault(fact.start, []).append(fact)
    for chain in by_start.values():
        if not any(_days(fact) > QUARTER.stop for fact in chain):
            continue
        previous = None
        for fact in sorted(chain, key=lambda item: item.end):
            if previous is None:
                if _days(fact) in QUARTER:
                    found[fact.end] = (fact.value, fact.filed)
            elif (fact.end - previous.end).days in QUARTER:
                direct = _direct(facts, fact)
                found[fact.end] = (_rest(fact, previous) if direct is None else direct,
                                   max(fact.filed, previous.filed))
            previous = fact
    for fact in facts:
        if _days(fact) in QUARTER and not any(abs((fact.end - end).days) <= 7 for end in found):
            found[fact.end] = (fact.value, fact.filed)
    return dict(sorted(found.items()))


def merged(doc: dict, name: str) -> dict[date, tuple[float, date]]:
    """A flow's quarters over its tags, the first tag that has a quarter giving it."""
    result: dict[date, tuple[float, date]] = {}
    for tag in TAGS[name]:
        for end, value in quarters(_flow(doc, tag)).items():
            if not any(abs((end - known).days) <= 7 for known in result):
                result[end] = value
    return dict(sorted(result.items()))


def trailing(facts: list[Fact], years: list[Fact] | None = None) -> dict | None:
    """The newest twelve months: a year as filed; the year before and this year to date less
    the same months of last year (which needs no report between them); or four consecutive
    quarters. The newest end wins, in that order on a tie. ``years``: the years to take the
    earlier year and its months from, another tag's (``facts``' own when not given)."""
    years = facts if years is None else years
    found = []
    newest = max((fact for fact in facts if _days(fact) in YEAR), key=lambda fact: fact.end,
                 default=None)
    if newest:
        found.append({"value": newest.value, "end": newest.end, "filed": newest.filed})
    for fact in sorted(facts, key=lambda fact: (fact.end, _days(fact)), reverse=True):
        if not QUARTER.start <= _days(fact) < YEAR.start:
            continue
        year = next((item for item in years if _days(item) in YEAR
                     and abs((fact.start - item.end).days - 1) <= 7), None)
        part = year and next((item for item in years if item.start == year.start
                              and abs(_days(item) - _days(fact)) <= 8), None)
        if part:
            direct = _direct(years, year) if (year.end - part.end).days in QUARTER else None
            found.append({"value": fact.value + _rest(year, part, direct), "end": fact.end,
                          "filed": max(fact.filed, year.filed, part.filed)})
            break
    if years is facts:
        discrete = quarters(facts)
        ends = sorted(discrete)
        for index in range(len(ends) - 1, 2, -1):
            four = ends[index - 3:index + 1]
            if all((later - earlier).days in QUARTER for earlier, later in zip(four, four[1:])):
                found.append({"value": sum(discrete[end][0] for end in four), "end": four[-1],
                              "filed": max(discrete[end][1] for end in four)})
                break
    return _newest(found)


def _newest(found: list[dict | None]) -> dict | None:
    """The twelve months with the newest end, the first of those within a week of each other."""
    best = None
    for item in found:
        if item and (best is None or item["end"] > best["end"] + timedelta(days=7)):
            best = item
    return best


def _same(one: list[Fact], other: list[Fact], since: date) -> bool:
    """Two tags of one flow that give the same value for every period both have since a day."""
    values = {(fact.start, fact.end): fact for fact in one if fact.end >= since}
    pairs = [(values[key], fact) for fact in other if (key := (fact.start, fact.end)) in values]
    return bool(pairs) and all({a.first, a.value, a.later} & {b.first, b.value, b.later}
                               for a, b in pairs)


def _best(doc: dict, name: str) -> dict | None:
    """A flow's trailing twelve months: each tag's, the newest end winning (the first tag on a
    tie), so one sum never mixes tags; unless a company changed its tag for the same figures
    (``_same``): then the earlier year is read from the tag it used, in the newer tag's place in
    the order."""
    flows = [_flow(doc, tag) for tag in TAGS[name]]
    found = []
    for facts in flows:
        found.append(trailing(facts))
        for other in flows:
            if other is not facts and facts and _same(
                    facts, other, facts[-1].end - timedelta(days=730)):
                found.append(trailing(facts, other))
    return _newest(found)


def _gross_ttm(doc: dict) -> dict | None:
    """Gross profit's trailing twelve months: as filed, or revenue less cost when that is newer."""
    filed = _best(doc, "gross_profit")
    revenue, cost = _best(doc, "revenue"), _best(doc, "cost")
    derived = revenue and cost and abs((revenue["end"] - cost["end"]).days) <= 7 and {
        "value": revenue["value"] - cost["value"], "end": revenue["end"],
        "filed": max(revenue["filed"], cost["filed"])}
    return _newest([filed, derived or None])


def _instants(doc: dict, name: str) -> list[Fact]:
    """A balance sheet item's instants over its tags, the first tag that has a date giving it."""
    result: dict[date, Fact] = {}
    for tag in TAGS[name]:
        for fact in _facts(doc, "us-gaap", tag, "USD"):
            if fact.start is None:
                result.setdefault(fact.end, fact)
    return [result[end] for end in sorted(result)]


def _equity(doc: dict) -> list[Fact]:
    """The equity at each date with the minority's share of subsidiaries, which is no debt. The
    larger of the two tags: some companies file only a part of equity, such as other
    comprehensive income, under the wider one (Agilent)."""
    result: dict[date, Fact] = {}
    for tag in TAGS["equity"]:
        for fact in _facts(doc, "us-gaap", tag, "USD"):
            held = result.get(fact.end)
            if fact.start is None and (held is None or fact.value > held.value):
                result[fact.end] = fact
    return [result[end] for end in sorted(result)]


def _at(items: list[Fact], target: date) -> Fact | None:
    near = [fact for fact in items if abs(fact.end - target) <= NEAR]
    return min(near, key=lambda fact: abs(fact.end - target), default=None)


def _point(fact: Fact | None) -> dict | None:
    return fact and {"value": fact.value, "end": fact.end, "filed": fact.filed}


def _alike(value: float, others: list[float]) -> bool:
    return all(other / 2 < value < other * 2 for other in others)


def _lowered(facts: list[Fact]) -> list[Fact]:
    """The counts with those filed a thousand or a million times too high brought down: such a
    count is like the four before it and the next one only when divided. The newest count needs
    four before it, as a company's first own count follows a shell's."""
    counts = list(facts)
    for index in range(1, len(counts)):
        near = counts[max(0, index - 4):index] + facts[index + 1:index + 2]
        beside = [fact.value for fact in near]
        if index + 1 == len(counts) and index < 4:
            break
        for scale in (1_000, 1_000_000):
            value = counts[index].value / scale
            if value >= LEAST_SHARES and _alike(value, beside):
                counts[index] = replace(counts[index], value=value)
                break
    return counts


def _same_scale(facts: list[Fact]) -> list[Fact]:
    """A company's counts, by date, at one scale (see the module notes). After ``_lowered``, a
    count ``FAR`` below the company's high ones (their 90th percentile) is in thousands when a
    thousandfold is like the nearest usual count; else it is left out, unless the counts stay so
    low to the newest one (reverse splits)."""
    counts = _lowered([fact for fact in facts if fact.value > 0])
    if not counts:
        return []
    high = sorted(fact.value for fact in counts)[int(len(counts) * 0.9)]
    usual = [index for index, fact in enumerate(counts) if fact.value * FAR > high]
    kept = []
    for index, fact in enumerate(counts):
        if fact.value * FAR > high:
            kept.append(fact)
            continue
        nearest = [near for near in (max((at for at in usual if at < index), default=None),
                                     min((at for at in usual if at > index), default=None))
                   if near is not None]
        if any(_alike(fact.value * 1000, [counts[near].value]) for near in nearest):
            kept.append(replace(fact, value=fact.value * 1000))
        elif index > usual[-1]:
            kept.append(fact)
    return kept


def shares(doc: dict) -> tuple[str | None, list[Fact]]:
    """Share counts by date: the cover page's, else each quarter's weighted average diluted."""
    cover = _same_scale(_facts(doc, "dei", COVER, "shares"))
    averages = _same_scale(_facts(doc, "us-gaap", AVERAGE, "shares"))
    if cover and not (averages and averages[-1].end - cover[-1].end > COVER_ENDED):
        return "cover", cover
    counted = {fact.end: fact for fact in averages if _days(fact) in QUARTER}
    for fact in averages:
        if _days(fact) in YEAR and not _at(list(counted.values()), fact.end):
            counted[fact.end] = fact
    return ("average", [counted[end] for end in sorted(counted)]) if counted else (None, [])


def _count(source: str | None, fact: Fact | None) -> dict | None:
    """A share count's point with the day its shares are those of (``basis``)."""
    return fact and {**_point(fact), "basis": fact.filed if source == "average" else fact.end}


def read(doc: dict) -> dict:
    """The checkup's values from one company's facts (dates as ISO strings in ``jsonable``)."""
    flows = {name: merged(doc, name) for name in ("revenue", "net_income", "cfo")}
    ttm = {name: _best(doc, name) for name in flows}
    ttm["gross_profit"] = _gross_ttm(doc)
    assets, equity = _instants(doc, "assets"), _equity(doc)
    newest = assets[-1] if assets else None
    source, counts = shares(doc)
    latest = counts[-1] if counts else None
    history = []
    for end in _one_calendar(flows["revenue"].keys() | flows["net_income"].keys())[-HISTORY:]:
        count = next((fact for fact in counts if end <= fact.end <= end + timedelta(days=100)),
                     None) if source == "cover" else _at(counts, end)
        total, owned = _at(assets, end), _at(equity, end)
        history.append({
            "end": end,
            **{name: _near(flows[name], end) for name in ("revenue", "net_income", "cfo")},
            "shares": count.value if count else None,
            "shares_basis": _count(source, count)["basis"] if count else None,
            "debt_ratio": (total.value - owned.value) / total.value
            if total and owned and total.value > 0 else None,
        })
    filed = [fact.filed for items in (assets, equity, counts) for fact in items[-1:]]
    filed += [value["filed"] for value in ttm.values() if value]
    return jsonable({
        "reading": READING,
        "ifrs": not doc.get("facts", {}).get("us-gaap") and bool(doc.get("facts", {}).get(
            "ifrs-full")),
        "ttm": ttm,
        "assets": _point(newest),
        "assets_prior": _point(_at(assets, newest.end - timedelta(days=365)) if newest else None),
        "equity": _point(_at(equity, newest.end) if newest else None),
        "shares_source": source,
        "shares": _count(source, latest),
        "shares_prior": _count(source, _at(counts, latest.end - timedelta(days=365))
                               if latest else None),
        "quarters": history,
        "latest_filed": max(filed, default=None),
    })


def _one_calendar(ends) -> list[date]:
    """Quarter ends without those of another fiscal calendar: a company that moved its year
    also gives last year's quarters on the new one. Kept from the newest end back."""
    kept: list[date] = []
    for end in sorted(ends, reverse=True):
        if not kept or (kept[-1] - end).days >= QUARTER.start - 7:
            kept.append(end)
    return kept[::-1]


def _near(found: dict[date, tuple[float, date]], end: date) -> float | None:
    match = [value for known, (value, _filed) in found.items() if abs((known - end).days) <= 7]
    return match[0] if match else None


def jsonable(value):
    """Dates as ISO strings, through dictionaries and lists."""
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    return value
