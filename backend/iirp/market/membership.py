"""Index membership over time: which tickers were in the S&P 500 or Nasdaq-100 on a day.

Each ``IndexMembership`` row is one stretch of one ticker's membership in one
index, from ``joined_on`` (its first day as a member) up to ``removed_on`` (its
first day no longer a member; empty while still a member). Tickers are in the
compared form of long-term series: upper case, "." read as "-".

Intervals are recorded from each saved weekly list (``source = "observed"``): a
change is dated on the day the list showing it was saved, up to a week after the
change took effect. Members already listed when recording began carry that day
as ``joined_on``; ``IndexConstituentState.membership_from`` is the first day an
index's membership is known, and earlier days have no answer. A renamed ticker
(FB to META) is two intervals, one closed and one opened.

Readers for studies that must not look only at today's members (survivorship
bias): ``members`` (point in time), ``intervals``, ``known_from``, ``Held`` (many tickers and
days, read once), ``held`` (the same rule as a SQL condition) and ``renamed_to`` (past codes whose
long-term prices are read under a company's code now); ``announcement``
(``announcements`` for many changes at once) gives the day a change was announced, where one
was saved from a checked AI answer (``iirp.supplement.index_dates``).
"""
from datetime import date

from sqlalchemy import and_, exists, func, or_, select, true

from iirp.analysis.calendar import ET
from iirp.models import IndexAnnouncement, IndexConstituentState, IndexMembership, LongPriceSeries

INDEXES = ("sp500", "nasdaq100")


def key(ticker: str) -> str:
    """The compared form of a ticker: upper case, "." read as "-"."""
    return ticker.strip().upper().replace(".", "-")


def record(s, state, rows, at) -> None:
    """Open and close intervals for one saved list, inside the caller's fenced transaction.

    ``rows`` are the list's members (``ticker`` and ``cik``); ``at`` is when it
    was saved. A ticker dropped and listed again on the same day keeps one interval.
    """
    day = at.astimezone(ET).date()
    listed = {key(row["ticker"]): row.get("cik") for row in rows}
    held = {row.ticker: row for row in s.scalars(select(IndexMembership).where(
        IndexMembership.index_name == state.index_name, IndexMembership.removed_on.is_(None)))}
    for ticker, row in held.items():
        if ticker in listed:
            row.cik = row.cik or listed[ticker]
        elif row.joined_on < day:
            row.removed_on = day
        else:
            # Listed and dropped on one day: never a member at a close.
            s.delete(row)
    for ticker in sorted(listed.keys() - held.keys()):
        again = s.scalar(select(IndexMembership).where(
            IndexMembership.index_name == state.index_name, IndexMembership.ticker == ticker,
            IndexMembership.removed_on == day))
        if again is not None:
            again.removed_on = None
        else:
            s.add(IndexMembership(index_name=state.index_name, ticker=ticker, cik=listed[ticker],
                                  joined_on=day, source="observed"))
    state.membership_from = state.membership_from or day
    s.flush()


def known_from(s, index_name: str) -> date | None:
    """The first day the membership of an index is known, or None when never recorded."""
    return s.scalar(select(IndexConstituentState.membership_from)
                    .where(IndexConstituentState.index_name == index_name))


def members(s, index_name: str, day: date) -> set[str] | None:
    """The tickers in an index on ``day``, or None before its membership is known."""
    first = known_from(s, index_name)
    if first is None or day < first:
        return None
    return set(s.scalars(select(IndexMembership.ticker).where(
        IndexMembership.index_name == index_name, IndexMembership.joined_on <= day,
        or_(IndexMembership.removed_on.is_(None), IndexMembership.removed_on > day))))


def intervals(s, index_name: str | None = None, ticker: str | None = None) -> list[dict]:
    """Membership intervals, by index, ticker and first day."""
    query = select(IndexMembership).order_by(IndexMembership.index_name, IndexMembership.ticker,
                                             IndexMembership.joined_on)
    if index_name is not None:
        query = query.where(IndexMembership.index_name == index_name)
    if ticker is not None:
        query = query.where(IndexMembership.ticker == key(ticker))
    return [{"index_name": row.index_name, "ticker": row.ticker, "cik": row.cik,
             "joined_on": row.joined_on, "removed_on": row.removed_on, "source": row.source}
            for row in s.scalars(query)]


class Held:
    """Whether a ticker was in either index on a day, from every interval read once.

    A day before the membership of both indexes is known has no answer and counts as held: a
    database whose lists were never imported keeps counting today's members, as before. A
    company's code now also holds while one of its past codes read under it (``renamed_to``)
    was a member.
    """

    def __init__(self, s):
        self.ranges: dict[str, list[tuple[date, date | None]]] = {}
        for row in s.execute(select(IndexMembership.ticker, IndexMembership.joined_on,
                                    IndexMembership.removed_on)):
            self.ranges.setdefault(row.ticker, []).append((row.joined_on, row.removed_on))
        for now_code, past in renamed_to(s).items():
            spans = [span for code in past for span in self.ranges.get(code, ())]
            self.ranges[now_code] = self.ranges.get(now_code, []) + spans
        self.known = known(s)

    def __call__(self, ticker: str, day: date) -> bool:
        if self.known is None or day < self.known:
            return True
        return any(start <= day and (end is None or day < end)
                   for start, end in self.ranges.get(key(ticker), ()))


def known(s) -> date | None:
    """The first day the membership of either index is known (``Held``'s rule), or None."""
    return s.scalar(select(func.min(IndexConstituentState.membership_from)))


def held(s, ticker, day):
    """``Held`` as a SQL condition on a ticker column (in the compared form) and a day column."""
    since = known(s)
    if since is None:
        return true()
    m = IndexMembership
    same = or_(m.ticker == ticker, *(and_(ticker == now_code, m.ticker.in_(past))
                                     for now_code, past in renamed_to(s).items()))
    return or_(day < since, exists().where(same, m.joined_on <= day,
                                           or_(m.removed_on.is_(None), m.removed_on > day)))


def renamed_to(s) -> dict[str, list[str]]:
    """Code now → the past member codes whose long-term series are downloaded from it
    (``iirp.market.long_prices.SOURCE``: Yahoo serves a renamed company's whole history only
    under its new code), so both series hold the same bars."""
    from iirp.market.long_prices import SOURCE

    found: dict[str, list[str]] = {}
    source = LongPriceSeries.details[SOURCE].astext
    for past, now_code in s.execute(select(LongPriceSeries.symbol, source).where(source.is_not(None))
                                    .order_by(LongPriceSeries.symbol)):
        found.setdefault(key(now_code), []).append(past)
    return found


def since(s, start: date) -> set[str]:
    """Tickers that were in either index on or after ``start``."""
    return set(s.scalars(select(IndexMembership.ticker).where(
        or_(IndexMembership.removed_on.is_(None), IndexMembership.removed_on > start))))


def left(s, ticker: str | None = None) -> dict[str, date]:
    """Tickers in neither index now (or just ``ticker``), with the day they last left one."""
    current = select(IndexMembership.ticker).where(IndexMembership.removed_on.is_(None))
    query = (select(IndexMembership.ticker, func.max(IndexMembership.removed_on))
             .where(IndexMembership.ticker.not_in(current)).group_by(IndexMembership.ticker))
    if ticker is not None:
        query = query.where(IndexMembership.ticker == key(ticker))
    return dict(s.execute(query).all())


def ticker_changes(rows) -> set[tuple[str, str]]:
    """(action, interval id) of the ends that are a ticker change, not an index change: an
    interval closed and another opened on one day in one index with one CIK."""
    opened = {(row.index_name, row.joined_on, row.cik): row for row in rows if row.cik}
    found = set()
    for row in rows:
        other = opened.get((row.index_name, row.removed_on, row.cik)) if row.cik else None
        if other is not None and other.ticker != row.ticker:
            found |= {("remove", row.id), ("add", other.id)}
    return found


def announcements(s, changes) -> dict[tuple[str, str], dict]:
    """The saved announcements of many changes, by (interval id, action): an interval's
    addition (``add``, on ``joined_on``) or removal (``remove``, on ``removed_on``).

    Empty unless announcement dates are used (``iirp.supplement.kinds.used``); a change is
    left out unless its saved row is enabled and the interval still has that change."""
    from iirp.supplement.kinds import used

    wanted = set(changes)
    if not wanted or not used(s, "index_dates"):
        return {}
    rows = s.execute(select(IndexAnnouncement, IndexMembership)
                     .join(IndexMembership, IndexMembership.id == IndexAnnouncement.membership_id)
                     .where(IndexAnnouncement.enabled.is_(True),
                            IndexAnnouncement.membership_id.in_(
                                {membership_id for membership_id, _ in wanted})))
    starts, found = {}, {}
    for row, interval in rows:
        if (row.membership_id, row.action) not in wanted:
            continue
        if row.action == "remove" and interval.removed_on is None:
            continue
        if interval.index_name not in starts:
            starts[interval.index_name] = known_from(s, interval.index_name)
        first = starts[interval.index_name]
        if row.action == "add" and (first is None or interval.joined_on <= first):
            continue
        found[(row.membership_id, row.action)] = {
            "id": row.id, "announced_on": row.announced_on, "session": row.announced_session,
            "effective_on": row.effective_on, "source": row.source, "url": row.url,
            "uncertain": row.uncertain}
    return found


def announcement(s, membership_id: str, action: str) -> dict | None:
    """The saved announcement of one change (``announcements``), or None."""
    return announcements(s, [(membership_id, action)]).get((membership_id, action))
