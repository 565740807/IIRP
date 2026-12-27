"""Sector activity by month: daily moves and volume against the year before.

Synthetic daily bars move by exactly ±1% every session (alternating), so the
root mean square of any run of returns is 1% and a month's activity is 1. A
chosen month moves by ±2% (activity 2 when the year before was plain) and
trades 1,500 shares a day instead of 1,000 (volume ratio 1.5).
"""

import math
import statistics
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from iirp.analysis import rotation, sector_activity
from iirp.analysis.calendar import ET, sessions
from iirp.db import session
from iirp.models import LongPriceBar, LongPriceSeries, Security, now

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

CUTOFF = date(2026, 4, 30)


def bars(start=date(2014, 1, 2), end=CUTOFF, *, moves=None, volumes=None, drop=(), zero=()):
    """Daily bars from ``start`` to ``end``: ±1% a session, or ±``moves[(year, month)]``,
    with 1,000 shares a day or ``volumes[(year, month)]``; ``drop`` and ``zero`` are dates
    left out or traded with no volume."""
    moves, volumes, output, close = moves or {}, volumes or {}, [], 100.0
    for index, day in enumerate(sessions(start, end)):
        if day in drop:
            continue
        size = moves.get((day.year, day.month), 0.01)
        previous, close = close, close * (1 + (size if index % 2 else -size))
        output.append({"date": day.isoformat(), "open": str(previous), "high": str(max(previous, close)),
                       "low": str(min(previous, close)), "close": str(close),
                       "volume": "0" if day in zero else str(volumes.get((day.year, day.month), 1000)),
                       "status": "VALID"})
    return output


def measured(daily, years=10, volume_from=None):
    rows = [{"id": "aaa", "sector": "aaa", "etf": "AAA"}]
    params = rotation.research_params(years=years)
    start = date(CUTOFF.year - years, 1, 1).isoformat()
    shown = [bar for bar in daily if bar["date"] >= start]
    study = rotation.studies(rows, {"AAA": shown}, None, params, CUTOFF)["AAA"]
    return sector_activity.measure(daily, study, volume_from)


def brute(daily, year, month):
    """Activity and volume ratio of one month, counted out bar by bar."""
    position = [index for index, bar in enumerate(daily)
                if bar["date"].startswith(f"{year}-{month:02d}-")]
    first, last = position[0], position[-1]
    closes = [float(bar["close"]) for bar in daily]
    returns = [closes[index] / closes[index - 1] - 1 for index in range(1, len(closes))]

    def rms(low, high):  # returns of bars low .. high - 1
        values = returns[low - 1:high - 1]
        return math.sqrt(sum(value * value for value in values) / len(values))
    volume = [float(bar["volume"]) for bar in daily]
    return (rms(first, last + 1) / rms(max(1, first - 255), first - 5),
            statistics.fmean(volume[first:last + 1]) / statistics.fmean(volume[first - 250:first]))


def test_a_month_twice_as_volatile_with_half_again_the_volume():
    daily = bars(moves={(2020, 3): 0.02}, volumes={(2020, 3): 1500})
    march = measured(daily)[2]
    assert float(march["years"][2020]["activity"]) == 2.0
    assert float(march["years"][2020]["volume"]) == 1.5
    # A plain year before and after a plain year: as active as usual.
    assert float(march["years"][2019]["activity"]) == 1.0
    assert float(march["years"][2019]["volume"]) == 1.0
    # March 2021 counts March 2020 in its year before, so it looks quieter than usual.
    activity, volume = brute(daily, 2021, 3)
    assert activity < 1 and volume < 1
    assert math.isclose(float(march["years"][2021]["activity"]), activity, rel_tol=1e-9)
    assert math.isclose(float(march["years"][2021]["volume"]), volume, rel_tol=1e-9)
    # Ten complete past years: the median is the plain 1.
    assert (march["activity_n"], march["volume_n"]) == (10, 10)
    assert float(march["activity"]) == 1.0 and float(march["volume"]) == 1.0


def test_the_median_is_over_the_complete_past_years_only():
    loud = {(2017, 6): 0.03, (2019, 6): 0.02, (2021, 6): 0.04, (2023, 6): 0.025, (2026, 3): 0.05}
    daily = bars(moves=loud)
    june, march = measured(daily)[5], measured(daily)[2]
    expected = [brute(daily, year, 6)[0] for year in range(2016, 2026)]
    assert math.isclose(float(june["activity"]), statistics.median(expected), rel_tol=1e-9)
    assert june["activity_n"] == 10
    # The current year's finished March has its value but stays out of the median.
    assert float(march["years"][2026]["activity"]) == 5.0
    assert float(march["activity"]) == 1.0 and march["activity_n"] == 10


def test_years_with_missing_bars_or_no_volume_are_left_out():
    daily = bars(drop={date(2019, 3, 14)}, zero={date(2018, 3, 9)})
    march = measured(daily)[2]
    # A month without every session has neither value; one without volume keeps its activity.
    assert 2019 not in march["years"]
    assert march["years"][2018]["volume"] is None and float(march["years"][2018]["activity"]) == 1.0
    assert (march["activity_n"], march["volume_n"]) == (9, 8)


def test_the_first_kept_year_has_no_year_before_it():
    # The store starts with 2016: even December has fewer than 240 sessions behind it,
    # while January 2017 has 252.
    daily = bars(start=date(2016, 1, 4))
    periods = measured(daily)
    assert periods[11]["years"][2016] == {"activity": None, "volume": None}
    assert (periods[2]["activity_n"], periods[11]["volume_n"]) == (9, 9)
    assert float(periods[0]["years"][2017]["activity"]) == 1.0
    assert periods[0]["years"][2017]["volume"] == "1.0000000000"


def test_a_gap_in_the_year_before_is_not_stepped_over():
    # Without June 2019 the year before March 2020 has about 230 returns on the exchange's
    # calendar: too few, so no activity, instead of a window stretched back past the gap.
    june = {day for day in sessions(date(2019, 6, 1), date(2019, 6, 30))}
    march = measured(bars(drop=june))[2]
    assert march["years"][2020]["activity"] is None
    assert float(march["years"][2021]["activity"]) == 1.0
    # Without the session before the month its first return is unknown: no activity, but
    # the volume (every session of the month, 249 of the 250 before) still counts.
    march = measured(bars(drop={date(2018, 2, 28)}))[2]
    assert march["years"][2018]["activity"] is None
    assert float(march["years"][2018]["volume"]) == 1.0


def test_volume_before_the_comparable_start_is_not_used():
    # March 2016's year before begins in March 2015, before the start: no volume ratio,
    # one year fewer in the median; the activity keeps all ten years.
    march = measured(bars(), volume_from=date(2015, 6, 1))[2]
    assert march["years"][2016]["volume"] is None and float(march["years"][2016]["activity"]) == 1.0
    assert float(march["years"][2017]["volume"]) == 1.0
    assert (march["activity_n"], march["volume_n"]) == (10, 9)


def test_the_sector_map_names_the_volume_breaks():
    from iirp.analysis.sectors import check_sector_map, comparable_starts, sector_map

    assert comparable_starts() == {"XLRE": date(2016, 9, 19), "XLC": date(2018, 9, 24)}
    broken = {**sector_map(), "sector": [{**sector_map()["sector"][0], "comparable_from": "2016-13-01"},
                                         *sector_map()["sector"][1:]]}
    with pytest.raises(ValueError, match="comparable_from"):
        check_sector_map(broken)


def test_the_color_center_is_the_median_of_every_cell():
    measures = {"AAA": [{"activity": "1.0", "volume": None}, {"activity": "3.0", "volume": "2.0"}],
                "BBB": [{"activity": "2.0", "volume": "1.0"}, {"activity": None, "volume": "4.0"}]}
    assert sector_activity.center(measures, "activity") == "2.0000000000"
    assert sector_activity.center(measures, "volume") == "2.0000000000"
    assert sector_activity.center({}, "activity") is None


# --- local reads --------------------------------------------------------------------

def store(symbol, daily):
    with session() as s, s.begin():
        security = Security(symbol=symbol, instrument="ETF", calendar="XNYS", status="VERIFIED")
        s.add(security)
        s.flush()
        first, last = date.fromisoformat(daily[0]["date"]), date.fromisoformat(daily[-1]["date"])
        series = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=first, start_date=first,
                                 end_date=last, complete_through=last, fetched_at=now(), needs_full=False,
                                 details={})
        s.add(series)
        s.flush()
        s.add_all(LongPriceBar(cache_id=series.id, session_date=date.fromisoformat(bar["date"]),
                               open=bar["open"], high=bar["high"], low=bar["low"], close=bar["close"],
                               volume=bar["volume"], status="VALID") for bar in daily)


def test_the_rotation_reads_the_year_before_from_the_long_term_store():
    from iirp.api.app import app

    rotation.forget()
    store("XLK", bars(start=date(2014, 6, 2), moves={(2020, 3): 0.02}, volumes={(2020, 3): 1500}))
    store("XLE", bars(start=date(2014, 6, 2)))
    store("^GSPC", bars(start=date(2014, 6, 2)))
    at = datetime(2026, 5, 1, 18, tzinfo=ET)
    with session() as s:
        result = rotation.read_rotation(s, years=10, month=3, at=at)
    cells = {cell["id"]: cell for cell in result["periods"][2]["cells"]}
    assert float(cells["information_technology"]["activity"]) == 1.0 and cells["information_technology"]["activity_n"] == 10
    assert cells["energy"]["volume_n"] == 10 and cells["utilities"].get("activity") is None
    xlk = next(row for row in result["detail"]["rows"] if row["etf"] == "XLK")
    year_2020 = next(year for year in xlk["years"] if year["year"] == 2020)
    assert float(year_2020["activity"]) == 2.0 and float(year_2020["volume"]) == 1.5
    assert year_2020["high_change"] is not None and year_2020["benchmark_change"] is not None
    assert float(result["activity_center"]) == 1.0 and float(result["volume_center"]) == 1.0
    # The research itself still starts with the first counted year.
    assert result["historical_years"][0] == 2016
    with TestClient(app) as client:
        body = client.get("/api/v1/sectors/rotation", params={"month": 3}).json()
        interval = client.get("/api/v1/sectors/rotation",
                              params={"kind": "interval", "start": "03-01", "end": "03-31"}).json()
    assert "activity_center" in body and body["detail"]["rows"][0]["activity_n"] >= 0
    assert interval["activity_center"] is None
    assert all(cell["activity"] is None for cell in interval["periods"][0]["cells"])
