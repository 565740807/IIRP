"""Tiingo EOD fallback for historical US stocks, on the Yahoo split-only basis."""

import csv
import hashlib
import io
import json
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, DecimalException
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import NamedTuple
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.dialects.postgresql import insert

from iirp.analysis.calendar import sessions
from iirp.config import refresh, settings
from iirp.db import session
from iirp.models import SourcePoll, now
from iirp.source_requests import client

PROVIDER = "tiingo"
CATALOG = "https://apimedia.tiingo.com/docs/tiingo/daily/supported_tickers.zip"
DAILY = "https://api.tiingo.com/tiingo/daily"
# Tiingo resets daily requests and monthly bandwidth "at midnight EST". Days and months are
# counted on that fixed offset; between Eastern midnight and it (an hour in summer) no request
# is sent, so a request falls on the same day whether the reset follows the clock or not.
EST = timezone(timedelta(hours=-5))
ET = ZoneInfo("America/New_York")
TICKER = re.compile(r"[A-Z][A-Z0-9-]{0,19}")
PRICE_BYTES = 950_000
PRICE_RESERVATION = 1_000_000  # Reserve before sending, including failed requests.
RECENT_BYTES = 50_000  # Two weeks of one code's rows are under 2 KB.
CATALOG_BYTES = 16 * 1024**2
# The version of the matching rules below. Raise it when they change: a member they found no
# usable history for is then checked again at once (``rules``), not a month after its last check.
RULES = 2


class Listing(NamedTuple):
    ticker: str
    exchange: str
    start: date
    end: date
    stock: bool  # The catalogue's asset type; it labels a few delisted stocks as ETFs.


class Catalogue(NamedTuple):
    codes: dict  # code -> its listings, None for one in another currency or without dates
    through: date  # the latest end date: the day the catalogue was written


class Unavailable(Exception):
    def __init__(self, outcome, retry_at=None, missing=()):
        self.outcome = outcome
        self.retry_at = retry_at
        self.missing = sorted(missing)  # The sessions an incomplete history lacks.


def enabled():
    """Whether this process holds a token: only the worker, which sends the requests."""
    return bool(settings().tiingo_api_key.strip())


def configured():
    """Whether a token is set: the worker's own, or, in the web process, which is not given
    it, the flag the start passes in its place (``tiingo_enabled``, deploy/compose.yaml)."""
    return enabled() or settings().tiingo_enabled


def _locked(s, at):
    s.execute(insert(SourcePoll).values(source=PROVIDER, next_poll_at=at)
              .on_conflict_do_nothing())
    return s.get(SourcePoll, PROVIDER, with_for_update=True)


def _hourly(caps, at, latest):
    """The requests of an hour a history (or ``latest``) request may be one of: on trading days
    history leaves ``reserved_per_hour`` to the latest session's late bars."""
    kept = caps["latest"]
    today = at.astimezone(ET).date()
    reserved = kept["enabled"] and not latest and bool(sessions(today, today))
    return caps["requests_per_hour"] - (kept["reserved_per_hour"] if reserved else 0)


def reserve(ticker, at, *, feature=False, latest=None, size=PRICE_RESERVATION):
    """Commit a request before sending it, including across child and worker restarts.

    The hourly cap counts the requests sent in the last 60 minutes (a rolling window), so
    bursts on both sides of a clock hour cannot exceed it. ``latest``: a request for the latest
    session's late bar, ``(session, how many codes only such requests may use in a month)``.
    ``size``: the bytes to reserve.
    """
    caps = refresh()["tiingo"]
    hourly = _hourly(caps, at, latest)
    day = at.astimezone(EST).date()
    month = day.replace(day=1)
    tomorrow = datetime.combine(day + timedelta(days=1), time.min, EST)
    next_month = datetime.combine((month + timedelta(days=32)).replace(day=1), time.min, EST)
    if at.astimezone(ET).date() != day:
        raise Unavailable("deferred", tomorrow)
    with session() as s, s.begin():
        row = _locked(s, at)
        if row.next_poll_at > at:
            raise Unavailable("deferred", row.next_poll_at)
        state = row.catchup or {}
        monthly = state.get("month") == str(month)
        daily = state.get("day") == str(day)
        symbols = set(state.get("symbols", [])) if monthly else set()
        requests = state.get("daily", 0) if daily else 0
        recent = sorted(sent for sent in map(datetime.fromisoformat, state.get("recent", []))
                        if sent > at - timedelta(hours=1))
        reserved = state.get("bytes", 0) if monthly else 0
        # The feature-only codes share at most half the places left by regular symbols.
        # Count actual provider codes under the same lock, including across worker restarts.
        extra = set(state.get("feature_symbols", [])) if monthly else set()
        if feature and ticker not in symbols:
            extra.add(ticker)
            if 2 * len(extra) > caps["symbols_per_month"] - len(symbols - extra):
                raise Unavailable("deferred", next_month)
        elif not feature and not latest:
            extra.discard(ticker)
        late = set(state.get("latest_symbols", [])) if monthly else set()
        counted = state.get("latest", {})
        if latest:
            session_day, places = latest
            sent = counted.get("requests", 0) if counted.get("session") == str(session_day) else 0
            if sent >= caps["latest"]["requests_per_session"]:
                raise Unavailable("deferred", tomorrow)
            if ticker not in symbols:
                late.add(ticker)
                if len(late) > places:
                    raise Unavailable("deferred", next_month)
            counted = {"session": str(session_day), "requests": sent + 1}
        else:
            late.discard(ticker)
        symbols.add(ticker)
        if len(symbols) > caps["symbols_per_month"] or (
            reserved + size > caps["bytes_per_month"]
        ):
            raise Unavailable("deferred", next_month)
        if requests >= caps["requests_per_day"]:
            raise Unavailable("deferred", tomorrow)
        if len(recent) >= hourly:
            raise Unavailable("deferred", recent[-hourly] + timedelta(hours=1))
        row.catchup = {
            "month": str(month), "symbols": sorted(symbols), "bytes": reserved + size,
            "feature_symbols": sorted(extra), "day": str(day), "daily": requests + 1,
            "recent": [sent.isoformat() for sent in (*recent, at)],
            **({"latest_symbols": sorted(late)} if late else {}),
            **({"latest": counted} if counted else {}),
        }
        row.next_poll_at = at


def latest_room(s, at, session_day):
    """How many requests for ``session_day``'s late bars can be sent now (``reserve``)."""
    caps = refresh()["tiingo"]
    row = s.get(SourcePoll, PROVIDER)
    if row is None:
        return caps["latest"]["requests_per_session"]
    if row.next_poll_at > at or at.astimezone(ET).date() != at.astimezone(EST).date():
        return 0
    state = row.catchup or {}
    recent = sum(datetime.fromisoformat(sent) > at - timedelta(hours=1)
                 for sent in state.get("recent", []))
    counted = state.get("latest", {})
    sent = counted.get("requests", 0) if counted.get("session") == str(session_day) else 0
    daily = state.get("daily", 0) if state.get("day") == str(at.astimezone(EST).date()) else 0
    return max(0, min(caps["requests_per_hour"] - recent, caps["requests_per_day"] - daily,
                      caps["latest"]["requests_per_session"] - sent))


def _postpone(until):
    with session() as s, s.begin():
        row = _locked(s, until)
        row.next_poll_at = max(row.next_poll_at, until)


def _download(url, limit, *, headers=None, params=None):
    with client(PROVIDER, timeout=15, follow_redirects=False) as http:
        with http.stream("GET", url, headers=headers, params=params) as response:
            response.raise_for_status()
            payload = bytearray()
            for chunk in response.iter_bytes(chunk_size=16_384):
                payload.extend(chunk)
                if len(payload) > limit:
                    raise Unavailable("invalid_response")
    return bytes(payload)


def _rows(data):
    return csv.DictReader(io.StringIO(data.decode("utf-8-sig")))


def _catalogue_file(day):
    return settings().runtime_dir / "provider-cache" / f"tiingo-tickers-{day}.zip"


def _catalogue_zip(day):
    """Download the public catalogue once per day and share it between worker processes."""
    path = _catalogue_file(day)
    if path.is_file():
        return path.read_bytes()
    data = _download(CATALOG, CATALOG_BYTES)
    path.parent.mkdir(parents=True, exist_ok=True)
    for old in path.parent.glob("tiingo-tickers-*.zip"):
        old.unlink(missing_ok=True)
    partial = path.with_suffix(f".{os.getpid()}.part")
    partial.write_bytes(data)
    partial.replace(path)
    return data


@lru_cache(maxsize=1)
def listings(day):
    """One public catalogue per day (``Catalogue``): each code's USD listings, None for one in
    another currency or without dates."""
    with ZipFile(io.BytesIO(_catalogue_zip(day))) as archive:
        member = archive.getinfo("supported_tickers.csv")
        if member.file_size > CATALOG_BYTES:
            raise Unavailable("invalid_response")
        rows = _rows(archive.read(member))
    catalogue, through = {}, date.min
    for row in rows:
        ticker = row["ticker"].upper()
        if not TICKER.fullmatch(ticker):
            continue
        listing = None
        if row["priceCurrency"] == "USD" and row["startDate"] and row["endDate"]:
            listing = Listing(ticker, row["exchange"].strip().upper(),
                              date.fromisoformat(row["startDate"]),
                              date.fromisoformat(row["endDate"]), row["assetType"] == "Stock")
            through = max(through, listing.end)
        catalogue[ticker] = (*catalogue.get(ticker, ()), listing)
    return Catalogue(catalogue, through)


def _catalogue(stamp):
    """Load the catalogue, or wait an hour after a failed download or an unreadable file."""
    with session() as s:
        row = s.get(SourcePoll, PROVIDER)
        retry = (row.catchup or {}).get("catalogue_retry_at") if row else None
    if retry and datetime.fromisoformat(retry) > stamp:
        raise Unavailable("deferred", datetime.fromisoformat(retry))
    day = stamp.astimezone(EST).date()
    try:
        return listings(day)
    except (Unavailable, httpx.HTTPError, BadZipFile, csv.Error, KeyError, ValueError):
        _catalogue_file(day).unlink(missing_ok=True)
        with session() as s, s.begin():
            row = _locked(s, stamp)
            retry = (stamp + timedelta(hours=1)).isoformat()
            row.catchup = {**(row.catchup or {}), "catalogue_retry_at": retry}
        raise


def served(rows, first, last):
    """The one listing of a code that can hold the prices of ``first``..``last``, cut before the
    code's next listing begins; else why there is none.

    Another listing lasting ``reused_gap_days`` or more that meets the dates (another company,
    another exchange, or a company that took the code over with its own older history), or one
    ending the same day, leaves which company the prices are of unknown. A shorter one is a
    catalogue artefact. A listing that began after the dates holds no price of them, so it does
    not hide the earlier one: Tiingo may no longer keep that one's history (a recycled code) and
    then answers without a bar.
    """
    if not rows or None in rows:
        raise Unavailable("no_listing")
    latest = max(rows, key=lambda row: (row.end, row.start))
    lasting = timedelta(days=refresh()["long_prices"]["reused_gap_days"])
    meeting = {row for row in rows if row.start <= last and row.end >= first
               and (row == latest or row.end - row.start >= lasting)}
    listing = next(iter(meeting), latest)
    if len(meeting) > 1 or any(row != listing and row.end == listing.end for row in rows):
        raise Unavailable("ambiguous_listing")
    following = [row.start for row in rows if row != listing and row.start > last]
    return listing._replace(
        end=min([listing.end, *(day - timedelta(days=1) for day in following)]))


def within(start, end, spans):
    """Membership spans cut at the listing's last trade, or None when one is not covered.

    An index removal takes effect up to ``removal_grace_days`` after an acquired company's
    last trade.
    """
    grace = timedelta(days=refresh()["tiingo"]["removal_grace_days"])
    if not spans or not all(start <= first <= end and last <= end + grace
                            for first, last in spans):
        return None
    return [(first, min(last, end)) for first, last in spans]


def manual(symbol):
    """The hand-kept entry of a former member (``[tiingo.tickers]``), or None."""
    entry = refresh()["tiingo"].get("tickers", {}).get(symbol)
    return dict(entry) if entry else None


def rules(symbol):
    """What a former member's check went by: ``RULES`` and its hand-kept entry and halts. A
    check that found no usable history under others is out of date."""
    kept = [RULES, manual(symbol), sorted(halts(symbol))]
    return hashlib.sha256(json.dumps(kept, default=str).encode()).hexdigest()[:12]


def matching(catalogue, symbol, spans):
    """The listing holding a former member's prices, cut at its last day, and the membership
    spans it covers; else ``Unavailable`` naming why.

    By the rules, the member's own code: its one listing at the time (``served``) must be a
    stock that stopped trading ``active_days`` or more before the catalogue was written. Yahoo
    no longer has the code; a listing still trading under it is another company's, or one whose
    history Tiingo filled in with a former holder's. A member under another code (a renamed
    or bankrupt company) or a stock the catalogue labels an ETF is matched only by its entry
    in ``[tiingo.tickers]``: the code, the listing's first day as checked (a changed catalogue
    record waits for another check) and the security's last day of trading (``through``);
    prices after it are of another security or none. An entry giving closing prices
    (``closes``) may name one of several listings of the time: the answer must hold them.
    """
    first, last = min(start for start, _ in spans), max(end for _, end in spans)
    entry = manual(symbol)
    rows = catalogue.codes.get(entry["ticker"] if entry else symbol)
    if entry and entry.get("closes"):
        rows = [row for row in rows or () if row and row.start == entry["listed"]]
        if not rows:
            raise Unavailable("mapping_changed")
    listing = served(rows, first, last)
    if entry:
        if (listing.start != entry["listed"] or listing.end < entry["through"]
                or not (listing.stock or entry.get("etf"))):
            raise Unavailable("mapping_changed")
        listing = listing._replace(end=entry["through"])
    elif not listing.stock:
        raise Unavailable("no_listing")
    elif listing.end + timedelta(days=refresh()["tiingo"]["active_days"]) > catalogue.through:
        raise Unavailable("listing_active")
    covered = within(listing.start, listing.end, spans)
    if not covered:
        raise Unavailable("no_listing")
    return listing, covered


def _number(raw):
    value = Decimal(raw)
    if not value.is_finite():
        raise Unavailable("invalid_response")
    return value


class Bar(NamedTuple):
    day: date
    prices: dict
    volume: Decimal
    dividend: Decimal
    split: Decimal


def bars(data, start, end):
    """Validated raw daily rows in date order."""
    result = []
    for row in sorted(_rows(data), key=lambda row: row["date"]):
        day = date.fromisoformat(row["date"])
        bar = Bar(day, {key: _number(row[key]) for key in ("open", "high", "low", "close")},
                  _number(row["volume"]), _number(row["divCash"]), _number(row["splitFactor"]))
        if (not start <= day <= end or (result and result[-1].day == day)
                or min(bar.split, *bar.prices.values()) <= 0 or min(bar.volume, bar.dividend) < 0):
            raise Unavailable("invalid_response")
        result.append(bar)
    return result


def confirmed(rows, closes):
    """Whether the raw closes agree with the published ones of an entry (``closes``: day ->
    price, within ``close_tolerance``) on those of its days the answer spans, at least one."""
    limit = Decimal(str(refresh()["tiingo"]["close_tolerance"]))
    held = {bar.day: bar.prices["close"] for bar in rows}
    due = {day: Decimal(str(price)) for key, price in closes.items()
           if rows and rows[0].day <= (day := date.fromisoformat(key)) <= rows[-1].day}
    return bool(due) and all(day in held and abs(held[day] - price) <= limit * price
                             for day, price in due.items())


def ended(rows, days, spans, halted=frozenset()):
    """The rows up to where the security stopped trading, once its membership is held.

    The catalogue can date a listing's end days or months after the last trade, with some or
    none of the sessions between answered. So the sessions from the membership's end on are
    kept up to the first one missing: none after it is used, so no split hidden in the gap can
    leave the kept prices on another basis. As an index removal takes effect up to
    ``removal_grace_days`` after the last trade, that session may be as much before the
    membership's end, unless the stock still traded after it. Bars without volume at the end
    repeat the last price and are dropped.
    """
    last = max(end for _, end in spans)
    settled = last - timedelta(days=refresh()["tiingo"]["removal_grace_days"])
    held = {bar.day for bar in rows}
    gap = next((day for day in days if day >= settled and day not in held | halted), None)
    if gap:
        if any(gap < bar.day <= last and bar.volume for bar in rows):
            raise Unavailable("incomplete_history", missing=[gap])
        rows = [bar for bar in rows if bar.day < gap]
    count = len(rows)
    while count and rows[count - 1].day >= settled and not rows[count - 1].volume:
        count -= 1
    return rows[:count]


def unbroken(rows, spans, halted=frozenset()):
    """The rows after the last break of more than ``reused_gap_days`` before the membership
    spans: a code's history can begin with another security, before a bankruptcy or a merger.
    A break whose every session is a checked halt (``halted``) is the same security; another
    one inside the membership leaves the history incomplete."""
    gap = timedelta(days=refresh()["long_prices"]["reused_gap_days"])
    first = min(start for start, _ in spans)
    low = 0
    for index in range(1, len(rows)):
        between = set(sessions(rows[index - 1].day + timedelta(days=1),
                               rows[index].day - timedelta(days=1)))
        if rows[index].day - rows[index - 1].day > gap and not between <= halted:
            if rows[index].day > first:
                raise Unavailable("incomplete_history", missing=between)
            low = index
    return rows[low:]


def halts(symbol):
    """Sessions a former member did not trade (``[tiingo.halts]``, each checked by hand): the
    only sessions its history may lack between its first and last bar."""
    return {date.fromisoformat(str(day))
            for day in refresh()["tiingo"].get("halts", {}).get(symbol, [])}


def split_only(rows):
    """Rebase raw OHLC, volume and cash dividends to shares on the last kept day."""
    records, factor = [], Decimal(1)
    for bar in reversed(rows):
        records.append({"date": str(bar.day), **{key: str(value / factor)
                                                for key, value in bar.prices.items()},
                        "volume": str(bar.volume * factor), "dividends": str(bar.dividend / factor),
                        "splits": str(bar.split if bar.split != 1 else 0)})
        factor *= bar.split
    return records[::-1]


def _prices(ticker, first, last, limit=PRICE_BYTES):
    """The validated raw rows of one price request, already reserved."""
    data = _download(f"{DAILY}/{ticker}/prices", limit,
                     headers={"Authorization": f"Token {settings().tiingo_api_key.strip()}"},
                     params={"startDate": str(first), "endDate": str(last), "format": "csv"})
    return bars(data, first, last)


def answered(read):
    """``read()``'s response, or a safe outcome without exposing credentials."""
    stamp, retry, missing = now(), None, ()
    try:
        return read()
    except Unavailable as exc:
        outcome, retry, missing = exc.outcome, exc.retry_at, exc.missing
    except httpx.HTTPStatusError as exc:
        outcome = "http_error"
        if exc.response.status_code in (401, 403, 429):
            wait = exc.response.headers.get("Retry-After", "")
            retry = stamp + timedelta(hours=1)
            if wait.isascii() and wait.isdigit() and len(wait) < 8:
                retry = max(retry, stamp + timedelta(seconds=int(wait)))
            elif wait:
                try:
                    retry = max(retry, parsedate_to_datetime(wait))
                except (TypeError, ValueError, OverflowError):
                    pass
            _postpone(retry)
    except httpx.TransportError:
        outcome = "network_error"
    except (BadZipFile, csv.Error, KeyError, TypeError, ValueError, DecimalException):
        outcome = "invalid_response"
    return {"provider": PROVIDER, "outcome": outcome,
            **({"retry_at": retry.isoformat()} if retry else {}),
            **({"missing": [str(day) for day in missing]} if missing else {})}


def fetch(ticker, start, end, spans, *, feature=False):
    """Return normalized provider records or a safe outcome, without exposing credentials."""
    if not enabled():
        return {"provider": PROVIDER, "outcome": "disabled"}
    held = spans

    def read():
        listing, spans = matching(_catalogue(now()), ticker, held)
        first, last = max(start, listing.start), min(end, listing.end)
        days = sessions(first, last)
        if not days:
            raise Unavailable("no_listing")
        # The first download of a day's catalogue can take a while: the request is counted
        # when it is sent.
        reserve(listing.ticker, now(), feature=feature)
        rows = _prices(listing.ticker, first, last)
        closes = (manual(ticker) or {}).get("closes")
        if rows and closes and not confirmed(rows, closes):
            raise Unavailable("identity_conflict")
        halted = halts(ticker)
        kept = unbroken(ended(rows, days, spans, halted), spans, halted)
        if not kept:
            raise Unavailable("incomplete_history")
        # The stretch the history must fill: from the asked start, bounded by the catalogue's
        # listing, or the bar after a break (another security before it), to the last trade.
        low, high = days[0] if kept[0] == rows[0] else kept[0].day, kept[-1].day
        # Every session in it: a missing one may have been a split day, and rebasing the
        # earlier prices without its factor would publish them at the wrong scale. Only a
        # checked halt may be missing, at either end as well.
        missing = set(sessions(low, high)) - halted - {bar.day for bar in kept}
        if missing:
            raise Unavailable("incomplete_history", missing=missing)
        # The stretch's bounds are the sessions the series may take; persist checks them again.
        return {"provider": PROVIDER, "symbol": ticker, "records": split_only(kept),
                "metadata": {"currency": "USD", "instrumentType": "EQUITY"},
                "listing": {"ticker": listing.ticker, "exchange": listing.exchange,
                            "start": str(low), "end": str(high),
                            **({"listed_through": str(last)} if high < days[-1] else {})}}

    return answered(read)


def recent(ticker, first, last, places):
    """The raw rows of a code's sessions ``first``..``last`` for the latest one's late bar, as
    records in the source's shares, or a safe outcome. ``places``: see ``reserve``."""
    if not enabled():
        return {"provider": PROVIDER, "outcome": "disabled"}

    def read():
        reserve(ticker, now(), latest=(last, places), size=RECENT_BYTES)
        rows = _prices(ticker, first, last, RECENT_BYTES)
        return {"provider": PROVIDER, "symbol": ticker,
                "records": [{"date": str(bar.day), **{key: str(value) for key, value in bar.prices.items()},
                             "volume": str(bar.volume), "dividends": str(bar.dividend),
                             "splits": str(bar.split if bar.split != 1 else 0)} for bar in rows]}

    return answered(read)


def adapter(target):
    """The module that prepares, fetches and saves a Tiingo job: a former member's history, or
    the latest session's late bar."""
    from iirp.market import tiingo_backfill, tiingo_latest
    return tiingo_latest if target.get("latest") else tiingo_backfill
