"""Calendar events by sector: each sector ETF's median excess over SPY in an event's windows.

Synthetic closes on every NYSE session: SPY stays at 100 except in a chosen month; an ETF gains
a chosen amount over March of each year and stays flat otherwise, so its March window's change
(the last March close against the last February close) is exactly that amount.
"""

from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient
from iirp.analysis import sector_events
from iirp.analysis.calendar import ET, sessions
from iirp.analysis.calendar_events import Bars, EventGroup, EventSpec, Window
from iirp.db import session
from iirp.market import stock_quotes, yahoo
from iirp.models import Job, LongPriceBar, LongPriceSeries, Security, now
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

CUTOFF = date(2026, 1, 30)
MARCH = EventGroup("test", (EventSpec("march", "test", lambda year, days: [
    Window(str(year), tuple(days.month(year, 3)))]),))


def closes(start, end, gains=None, drop=()):
    """Closes from ``start`` to ``end``: 100, times (1 + gains[year]) spread over that March."""
    gains, level, days, values = gains or {}, 100.0, [], []
    every = sessions(start, end)
    march = {year: sum(1 for day in every if day.year == year and day.month == 3) for year in gains}
    for day in every:
        if day.month == 3 and day.year in gains:
            level *= (1 + gains[day.year]) ** (1 / march[day.year])
        if day not in drop:
            days.append(day)
            values.append(level)
    return days, values


def bars(symbol, start=date(1995, 1, 3), end=CUTOFF, **options):
    days, values = closes(start, end, **options)
    return Bars(symbol, days, values, values, values, values)


def computed(own, spy=None, starts=None, cutoff=CUTOFF):
    etfs = [{"id": "aaa", "sector": "aaa", "etf": "AAA"}]
    found = sector_events.table(etfs, {"AAA": own, "SPY": spy or bars("SPY")}, cutoff, (MARCH,),
                                starts or {})
    return found[0]["events"][0]["cells"][0]


def test_the_median_excess_over_spy_and_the_counts():
    # March gains of +3% in 2015–2025 and -1% in 2004–2014; before 2004 flat. SPY is flat.
    gains = {**{year: 0.03 for year in range(2015, 2026)},
             **{year: -0.01 for year in range(2004, 2015)}}
    cell = computed(bars("AAA", gains=gains))
    # 1999–2025: 27 windows (from 1999 although both codes start in 1995; March 2026 is ahead).
    assert (cell["n"], cell["first_year"], cell["last_year"]) == (27, 1999, 2025)
    assert (cell["beat"], cell["up"]) == (11, 11)
    # 11 at -1%, 5 flat (1999–2003), 11 at +3%: the 14th of 27 is flat.
    assert abs(cell["median"]) < 1e-9 and cell["small_sample"] is False


def test_spy_moving_in_the_window_is_subtracted():
    spy = bars("SPY", gains={year: 0.02 for year in range(1999, 2026)})
    cell = computed(bars("AAA", gains={year: 0.01 for year in range(1999, 2026)}), spy)
    assert abs(cell["median"] - -0.01) < 1e-6 and (cell["beat"], cell["up"]) == (0, 27)


def test_a_late_etf_is_a_small_sample_and_a_comparable_start_drops_earlier_windows():
    late = computed(bars("AAA", start=date(2018, 1, 2),
                         gains={year: 0.01 for year in range(2018, 2026)}))
    assert (late["n"], late["first_year"], late["small_sample"]) == (8, 2018, True)
    # A comparable start in September 2016: March 2016 and earlier are not compared.
    cell = computed(bars("AAA"), starts={"AAA": date(2016, 9, 19)})
    assert (cell["n"], cell["first_year"]) == (9, 2017)


OCTOBER = EventGroup("test", (EventSpec("october", "test", lambda year, days: [
    Window(str(year), tuple(days.month(year, 10)))]),))
# Like New Year's: the last two December sessions and the first two of January, labelled with
# the January's year.
TURN = EventGroup("test", (EventSpec("turn", "test", lambda year, days: [
    Window(str(year), (*days.month(year - 1, 12)[-2:], *days.month(year, 1)[:2]))]),))


def one(group, own, starts=None, cutoff=CUTOFF):
    etfs = [{"id": "aaa", "sector": "aaa", "etf": "AAA"}]
    found = sector_events.table(etfs, {"AAA": own, "SPY": bars("SPY")}, cutoff, (group,),
                                starts or {})
    return found[0]["events"][0]["cells"][0]


def test_a_comparable_start_counts_its_own_year_from_that_day():
    # Bars from 2018-06-19 (first complete year 2019), comparable from 2018-09-24: October 2018
    # counts, as do 2019–2025.
    own = bars("AAA", start=date(2018, 6, 19))
    cell = one(OCTOBER, own, {"AAA": date(2018, 9, 24)})
    assert (cell["n"], cell["first_year"], cell["last_year"]) == (8, 2018, 2025)
    # Without a comparable start the first complete year rule holds: from 2019.
    assert one(OCTOBER, own)["first_year"] == 2019
    # A window beginning before the start is still left out: not March 2018.
    assert one(MARCH, own, {"AAA": date(2018, 9, 24)})["first_year"] == 2019


def test_years_are_the_windows_labels():
    # The 1999 window begins in December 1998; it is the 1999 window, as on the calendar page.
    cell = one(TURN, bars("AAA"))
    assert (cell["first_year"], cell["last_year"], cell["n"]) == (1999, 2026, 28)


def test_missing_bars_and_running_windows_are_left_out():
    # SPY without a session in March 2010, the ETF without the session before March 2012.
    spy = bars("SPY", drop={date(2010, 3, 10)})
    cell = computed(bars("AAA", drop={date(2012, 2, 29)}), spy)
    assert cell["n"] == 25
    # On 2026-03-15 the March 2026 window is still running: not counted.
    running = computed(bars("AAA", end=date(2026, 3, 13)), bars("SPY", end=date(2026, 3, 13)),
                       cutoff=date(2026, 3, 13))
    assert running["n"] == 27 and running["last_year"] == 2025
    assert computed(bars("AAA", start=date(2026, 1, 2))) is None


# --- local reads ----------------------------------------------------------------------------

def store(symbol, days, values):
    with session() as s, s.begin():
        security = Security(symbol=symbol, instrument="ETF", calendar="XNYS", status="VERIFIED")
        s.add(security)
        s.flush()
        series = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=days[0],
                                 start_date=days[0], end_date=days[-1], complete_through=days[-1],
                                 fetched_at=now(), needs_full=False, details={})
        s.add(series)
        s.flush()
        s.add_all(LongPriceBar(cache_id=series.id, session_date=day, open=value, high=value,
                               low=value, close=value, volume=1000, status="VALID")
                  for day, value in zip(days, values, strict=True))


def test_the_table_reads_the_long_term_store_once_and_keeps_it(monkeypatch):
    from iirp.api.app import app

    def forbidden(*args, **kwargs):
        raise AssertionError("the sector events table must not call a provider")

    monkeypatch.setattr(yahoo, "fetch_market", forbidden)
    monkeypatch.setattr(stock_quotes, "fetch_stock_quotes", forbidden)
    sector_events.forget()
    end = date(2025, 12, 31)
    store("SPY", *closes(date(1998, 12, 22), end))
    store("XLK", *closes(date(1998, 12, 22), end, gains={year: 0.02 for year in range(1999, 2026)}))
    store("XLRE", *closes(date(2015, 10, 8), end))
    at = datetime(2026, 1, 5, 18, tzinfo=ET)
    with session() as s:
        first = sector_events.read_sector_events(s, at=at)
        again = sector_events.read_sector_events(s, at=at + timedelta(hours=1))
    assert again["computed_at"] == first["computed_at"]
    items = {item["etf"]: item for item in first["items"]}
    assert items["XLK"]["status"] == "available" and items["XLV"]["status"] == "no_prices"
    assert items["XLRE"]["comparable_from"] == date(2016, 9, 19)
    column = {item["etf"]: position for position, item in enumerate(first["items"])}
    events = {event["key"]: event for group in first["groups"] for event in group["events"]}
    assert {"santa_rally", "january", "sell_in_may"} <= set(events)
    # January: XLK and SPY are both flat then (XLK gains only in March).
    january = events["january"]["cells"]
    assert january[column["XLK"]]["n"] == 27 and january[column["XLK"]]["median"] == 0
    assert january[column["XLV"]] is None
    # XLRE: January windows from 2017 on (comparable from 2016-09-19), 9 of them, a small sample.
    assert (january[column["XLRE"]]["first_year"], january[column["XLRE"]]["n"]) == (2017, 9)
    assert january[column["XLRE"]]["small_sample"] is True
    with session() as s, s.begin():
        s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "XLK")).generation += 1
    with session() as s:
        changed = sector_events.read_sector_events(s, at=at + timedelta(hours=2))
    assert changed["computed_at"] != first["computed_at"]
    with TestClient(app) as client:
        body = client.get("/api/v1/sectors/calendar-events").json()
    assert body["benchmark"] == "SPY" and len(body["items"]) == 11
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Job)) == 0
