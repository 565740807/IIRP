"""Calendar event windows: the rules' dates and the statistics on synthetic daily bars."""

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from iirp.analysis import calendar_events as ce
from iirp.analysis.calendar import ET, sessions
from iirp.analysis.distributions import wilson_interval

EVENTS = {event.key: event for group in ce.built_in() for event in group.events}
CALENDAR = ce.Sessions(ce.calendar_sessions(date(2026, 12, 18)))


def windows(key, year, days=CALENDAR):
    return EVENTS[key].windows(year, days)


def only(key, year):
    (window,) = windows(key, year)
    return window


def test_the_configuration_lists_22_events_in_three_groups():
    found = ce.built_in()
    assert [group.key for group in found] == ["holiday", "season", "options"]
    assert [len(group.events) for group in found] == [10, 9, 3]
    assert all(event.source and event.source.startswith("https://") for event in EVENTS.values())
    assert {key for key, event in EVENTS.items() if event.single_days} == {
        event.key for event in found[0].events}
    assert {key for key, event in EVENTS.items() if event.barometer} == {"first_five_days", "january"}


@pytest.mark.parametrize(("key", "year", "expected"), [
    ("thanksgiving", 2025, date(2025, 11, 27)),
    ("good_friday", 2025, date(2025, 4, 18)),
    ("memorial_day", 2025, date(2025, 5, 26)),
    ("presidents_day", 2025, date(2025, 2, 17)),
    ("mlk_day", 1998, date(1998, 1, 19)),
    ("labor_day", 2025, date(2025, 9, 1)),
])
def test_holidays_fall_on_their_known_dates(key, year, expected):
    window = only(key, year)
    assert window.marks == (("holiday", expected),)
    assert window.days[2] < expected < window.days[3]
    assert sessions(expected, expected) == []


def test_holiday_rules_before_the_monday_holiday_act():
    assert EVENTS["memorial_day"].windows(1965, CALENDAR) == []  # No calendar sessions before 1970.
    assert ce.holiday_date([{"until": 1970, "month": 5, "day": 30},
                            {"from": 1971, "month": 5, "weekday": 0, "nth": -1}], 1965) \
        == date(1965, 5, 30)
    assert ce.holiday_date([{"until": 1941, "month": 11, "weekday": 3, "nth": -1},
                            {"from": 1942, "month": 11, "weekday": 3, "nth": 4}], 1939) \
        == date(1939, 11, 30)
    assert ce.easter(2025) == date(2025, 4, 20) and ce.easter(1950) == date(1950, 4, 9)


def test_holidays_count_from_the_year_the_exchange_first_closed():
    assert (EVENTS["mlk_day"].first_year, EVENTS["juneteenth"].first_year) == (1998, 2022)
    assert EVENTS["christmas"].first_year == ce.EARLIEST_YEAR
    assert (EVENTS["quad_witching"].first_year, EVENTS["monthly_expiry"].first_year) == (1984, 1973)


def test_a_weekend_holiday_keeps_three_sessions_on_each_side():
    # Christmas 2022 was a Sunday, observed (closed) on Monday the 26th.
    assert only("christmas", 2022).days == (
        date(2022, 12, 21), date(2022, 12, 22), date(2022, 12, 23),
        date(2022, 12, 27), date(2022, 12, 28), date(2022, 12, 29))
    # New Year's Day 2022 was a Saturday; Friday 2021-12-31 was a session.
    assert only("new_year", 2022).days == (
        date(2021, 12, 29), date(2021, 12, 30), date(2021, 12, 31),
        date(2022, 1, 3), date(2022, 1, 4), date(2022, 1, 5))


def test_seasonal_windows():
    santa = only("santa_rally", 2025)
    assert santa.label == "2025" and santa.days == (
        date(2025, 12, 24), date(2025, 12, 26), date(2025, 12, 29), date(2025, 12, 30),
        date(2025, 12, 31), date(2026, 1, 2), date(2026, 1, 5))
    assert only("thanksgiving_trade", 2025).days == (date(2025, 11, 26), date(2025, 11, 28))
    assert only("first_five_days", 2025).days[-1] == date(2025, 1, 8)
    winter = only("winter_half", 2025)
    assert winter.label == "2025/26"
    assert (winter.days[0], winter.days[-1]) == (date(2025, 11, 3), date(2026, 4, 30))
    may = only("sell_in_may", 2025)
    assert (may.days[0], may.days[-1]) == (date(2025, 5, 1), date(2025, 10, 31))
    months = windows("turn_of_month", 2025)
    assert len(months) == 12 and months[0].label == "2025-01"
    assert months[11].days == (date(2025, 12, 31), date(2026, 1, 2), date(2026, 1, 5),
                               date(2026, 1, 6))


def test_options_expiration_weeks():
    quarters = windows("quad_witching", 2025)
    assert [window.label for window in quarters] == ["2025-03", "2025-06", "2025-09", "2025-12"]
    december = quarters[-1]
    assert december.days == tuple(date(2025, 12, day) for day in range(15, 20))
    assert december.marks == (("expiry", date(2025, 12, 19)),)
    assert windows("after_quad_witching", 2025)[-1].days[0] == date(2025, 12, 22)
    assert [window.label[-2:] for window in windows("monthly_expiry", 2025)] == [
        "01", "02", "04", "05", "07", "08", "10", "11"]
    # 2025-04-18 was Good Friday: the expiration week has four sessions, and options expired on
    # the Thursday; so did June's quarter in 2026 (Juneteenth on the Friday).
    april = windows("monthly_expiry", 2025)[2]
    assert len(april.days) == 4 and april.marks == (("expiry", date(2025, 4, 17)),)
    june = windows("quad_witching", 2026)[1]
    assert june.days[-1] == date(2026, 6, 18) and june.marks == (("expiry", date(2026, 6, 18)),)


def test_unscheduled_closures_only_shorten_the_sessions():
    september = only("september", 2001)
    assert len(september.days) == 15
    assert date(2001, 9, 10) in september.days and date(2001, 9, 17) in september.days
    assert not {date(2001, 9, day) for day in range(11, 15)} & set(september.days)


def test_the_next_window_and_whether_it_is_running():
    saturday = date(2026, 12, 19)
    christmas = ce._next(EVENTS["christmas"], CALENDAR, date(2026, 12, 18), saturday)
    assert (christmas["start"], christmas["end"]) == (date(2026, 12, 22), date(2026, 12, 30))
    assert (christmas["running"], christmas["starts_in_days"], christmas["upcoming"]) == (False, 3, True)
    santa = ce._next(EVENTS["santa_rally"], CALENDAR, date(2026, 12, 18), saturday)
    assert santa["start"] == date(2026, 12, 24) and santa["end"] == date(2027, 1, 5)
    running = ce._next(EVENTS["christmas"], CALENDAR, date(2026, 12, 23), date(2026, 12, 23))
    assert running["running"] and running["upcoming"]
    september = ce._next(EVENTS["september"], CALENDAR, date(2026, 12, 18), saturday)
    assert september["start"] == date(2027, 9, 1) and not september["upcoming"]


def test_sessions_before_1970_are_the_codes_own_bars():
    # The library's XNYS calendar has no holidays before 1970.
    assert sessions(date(1950, 12, 25), date(1950, 12, 25)) == [date(1950, 12, 25)]
    stored = [day for day in sessions(date(1950, 12, 18), date(1951, 1, 10))
              if day not in (date(1950, 12, 25), date(1951, 1, 1))]
    days = ce.session_list(synthetic(stored), ce.calendar_sessions(date(2026, 12, 18)))
    christmas = EVENTS["christmas"].windows(1950, days)[0]
    assert christmas.days == (date(1950, 12, 20), date(1950, 12, 21), date(1950, 12, 22),
                              date(1950, 12, 26), date(1950, 12, 27), date(1950, 12, 28))


# --- statistics on synthetic bars ------------------------------------------------------------

def synthetic(days, step=lambda index: 0.001, start=100.0):
    """Bars on these days; each close moves by ``step(index)`` (a ratio) from the previous."""
    closes, value = [], start
    for index in range(len(days)):
        value = value * (1 + step(index)) if index else value
        closes.append(value)
    return ce.Bars("SYN", list(days), closes, closes, closes, closes)


def study(bars, key, cutoff=date(2025, 12, 31)):
    days = ce.session_list(bars, ce.calendar_sessions(cutoff))
    return ce.study_event(EVENTS[key], bars, days, cutoff)


DAYS = sessions(date(2014, 1, 1), date(2025, 12, 31))


def test_a_change_runs_from_the_close_before_the_window():
    bars = synthetic(DAYS, step=lambda index: 0.01 if index % 3 else -0.005)
    result = study(bars, "christmas")
    (latest,) = [item for item in result["windows"] if item["label"] == "2024"]
    before = bars.position(date(2024, 12, 19))
    assert latest["start"] == date(2024, 12, 20) and latest["end"] == date(2024, 12, 30)
    assert latest["change"] == pytest.approx(bars.close[bars.position(date(2024, 12, 30))]
                                             / bars.close[before] - 1)
    assert latest["path"][0] == pytest.approx(bars.close[before + 1] / bars.close[before] - 1)
    # 2014 is the first complete stored year.
    assert [item["year"] for item in result["windows"]] == list(range(2014, 2026))


def test_a_window_missing_a_bar_is_left_out():
    days = [day for day in DAYS if day != date(2024, 12, 23)]
    result = study(synthetic(days), "christmas")
    assert "2024" not in [item["label"] for item in result["windows"]]
    assert result["stats"]["n"] == 11
    # The close before the window missing: left out as well.
    days = [day for day in DAYS if day != date(2023, 12, 19)]
    assert "2023" not in [item["label"] for item in study(synthetic(days), "christmas")["windows"]]


def test_windows_across_the_year_end():
    result = study(synthetic(DAYS), "santa_rally")
    santa = next(item for item in result["windows"] if item["label"] == "2024")
    assert (santa["start"], santa["end"]) == (date(2024, 12, 24), date(2025, 1, 3))
    assert santa["change"] == pytest.approx(1.001 ** 7 - 1)
    new_year = next(item for item in study(synthetic(DAYS), "new_year")["windows"]
                    if item["label"] == "2025")
    assert (new_year["start"], new_year["end"]) == (date(2024, 12, 27), date(2025, 1, 6))
    # The years are the windows' own: the first New Year's window begins in December 2014.
    stats = study(synthetic(DAYS), "new_year")["stats"]
    assert (stats["first_year"], stats["last_year"]) == (2015, 2025)
    santa_stats = study(synthetic(DAYS), "santa_rally")["stats"]
    assert (santa_stats["first_year"], santa_stats["last_year"]) == (2014, 2024)


def test_a_running_window_is_outside_the_statistics():
    days = sessions(date(2014, 1, 1), date(2026, 12, 23))
    cutoff = date(2026, 12, 23)
    result = study(synthetic(days), "christmas", cutoff)
    assert result["running"]["label"] == "2026" and result["running"]["running"]
    assert result["running"]["end"] == cutoff and len(result["running"]["path"]) == 2
    assert result["stats"]["n"] == 12 and result["stats"]["last_year"] == 2025
    # New Year's 2027 window has not begun.
    assert all(item["label"] != "2027" for item in study(synthetic(days), "new_year", cutoff)["windows"])


def test_the_random_baseline_has_the_windows_length():
    bars = synthetic(DAYS, step=lambda index: 0.004 if index % 2 else -0.003)
    holiday = study(bars, "christmas")["stats"]
    assert holiday["baseline"]["length"] == 6
    assert holiday["baseline"]["n"] == len(DAYS) - 6
    month = study(bars, "october")["stats"]
    assert 21 <= month["baseline"]["length"] <= 23
    assert study(bars, "turn_of_month")["stats"]["baseline"]["length"] == 4


def test_up_counts_carry_their_wilson_interval():
    bars = synthetic(DAYS, step=lambda index: 0.002 if index % 5 else -0.006)
    stats = study(bars, "september")["stats"]
    low, high = wilson_interval(stats["up"], stats["n"])
    assert (stats["up_low"], stats["up_high"]) == (float(low), float(high))
    assert stats["n"] == 12 and stats["small_sample"] is False


def test_the_volatility_ratio_is_one_when_daily_moves_never_change_size():
    bars = synthetic(DAYS, step=lambda index: 0.01 if index % 2 else -0.01)
    for key in ("christmas", "october", "turn_of_month"):
        stats = study(bars, key)["stats"]
        assert stats["vol_ratio"] == pytest.approx(1.0)
        assert stats["baseline"]["vol"] == pytest.approx(1.0)


def test_statistics_of_known_changes():
    bars = synthetic(DAYS)
    stats = study(bars, "thanksgiving_trade")["stats"]
    assert (stats["n"], stats["up"]) == (12, 12)
    assert stats["median"] == pytest.approx(1.001 ** 2 - 1)
    assert stats["amplitude_ratio"] == pytest.approx(1.0)
    assert stats["small_sample"] is False and stats["first_year"] == 2014


def test_single_days_and_the_barometer():
    bars = synthetic(DAYS, step=lambda index: 0.003 if index % 4 else -0.002)
    days = ce.session_list(bars, ce.calendar_sessions(date(2025, 12, 31)))
    result = ce.study_event(EVENTS["independence_day"], bars, days, date(2025, 12, 31))
    figures = ce.single_days(result, bars)
    assert figures["before"]["n"] == figures["after"]["n"] == 12
    january = ce.study_event(EVENTS["january"], bars, days, date(2025, 12, 31))
    table = ce.barometer(january, bars, days, date(2025, 12, 31))
    # January 2014 has no close before it (the bars start on 2014-01-02).
    assert table["up"]["n"] + table["down"]["n"] == 11
    path = ce.median_path(january)
    assert path[0]["offset"] == 1 and path[0]["q25"] <= path[0]["median"] <= path[0]["q75"]


def test_codes_are_checked():
    assert ce.parse_symbols(None) == ["SPY", "QQQ", "^GSPC"]
    assert ce.parse_symbols(" spy, qqq ,SPY") == ["SPY", "QQQ"]
    with pytest.raises(ce.UserError):
        ce.parse_symbols("A,B,C,D,E")
    with pytest.raises(ce.UserError):
        ce.parse_symbols(" , ")


def test_figures_end_at_the_last_saved_session():
    saved = SimpleNamespace(complete_through=date(2026, 12, 22))
    # Before Wednesday's close, after it while the bar settles, and after the settle time while
    # the evening update has not saved it: Tuesday. Once saved: Wednesday.
    for hour, minute in ((15, 0), (16, 30), (18, 0)):
        assert ce.through(saved, datetime(2026, 12, 23, hour, minute, tzinfo=ET)) == date(2026, 12, 22)
    saved.complete_through = date(2026, 12, 23)
    assert ce.through(saved, datetime(2026, 12, 23, 18, tzinfo=ET)) == date(2026, 12, 23)
    assert ce.through(saved, datetime(2026, 12, 23, 16, 30, tzinfo=ET)) == date(2026, 12, 22)


def test_an_optional_feature_adds_its_group_after_the_built_in_ones(monkeypatch):
    from iirp import extensions

    def windows(year, days):
        day = date(year, 11, 3)
        return [ce.Window(str(year), tuple(days.before(day, 2) + days.after(day, 2)))]
    extra = ce.EventGroup("extra", (ce.EventSpec("extra_day", "extra", windows),))
    monkeypatch.setattr(extensions, "provided",
                        lambda name: (extra,) if name == "CALENDAR_EVENT_GROUPS" else ())
    assert [group.key for group in ce.groups()] == ["holiday", "season", "options", "extra"]
    result = study(synthetic(DAYS), "christmas")
    assert result["stats"]["n"] == 12
    days = ce.session_list(synthetic(DAYS), ce.calendar_sessions(date(2025, 12, 31)))
    found = ce.study_event(extra.events[0], synthetic(DAYS), days, date(2025, 12, 31))
    assert found["stats"]["n"] == 12 and found["stats"]["baseline"]["length"] == 4
    twice = ce.EventGroup("other", (ce.EventSpec("christmas", "other", windows),))
    monkeypatch.setattr(extensions, "provided",
                        lambda name: (twice,) if name == "CALENDAR_EVENT_GROUPS" else ())
    with pytest.raises(ce.UserError):
        ce.groups()
