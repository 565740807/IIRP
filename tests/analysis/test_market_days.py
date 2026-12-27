"""The NYSE's closures and early closes, each with its holiday (``iirp.analysis.calendar``)."""
from datetime import date, timedelta

from iirp.analysis import calendar
from iirp.analysis.calendar import MarketDay
from iirp.messages import saved_name


def test_a_years_closures_and_early_closes_are_named():
    found = calendar.market_days(date(2026, 11, 1), date(2027, 7, 31))
    assert [(str(item.day), item.kind, item.holiday) for item in found] == [
        ("2026-11-26", "closed", "thanksgiving"),
        ("2026-11-27", "early_close", "after_thanksgiving"),
        ("2026-12-24", "early_close", "christmas_eve"), ("2026-12-25", "closed", "christmas"),
        ("2027-01-01", "closed", "new_year"), ("2027-01-18", "closed", "mlk"),
        ("2027-02-15", "closed", "presidents"), ("2027-03-26", "closed", "good_friday"),
        ("2027-05-31", "closed", "memorial"), ("2027-06-18", "closed", "juneteenth"),
        ("2027-07-05", "closed", "independence")]
    # Every scheduled day of the coming years has a name, one for each language.
    ahead = calendar.market_days(date(2026, 1, 1), date(2035, 12, 31))
    assert all(item.holiday for item in ahead)
    for language in ("zh", "en"):
        names = {item.holiday: saved_name(f"market_day.{item.holiday}", language=language)
                 for item in ahead}
        assert len(names) == len(set(names.values())) == 13
    assert calendar.market_days(date(2026, 12, 26), date(2026, 12, 25)) == []


def test_an_early_close_is_at_one_eastern_in_winter_and_summer():
    winter, = calendar.market_days(date(2026, 12, 24), date(2026, 12, 24))
    summer, = calendar.market_days(date(2025, 7, 3), date(2025, 7, 3))
    assert [item.close.strftime("%H:%M") for item in (winter, summer)
            ] == ["13:00", "13:00"]
    # The same hour in New York, an hour apart in UTC.
    assert [item.close.utcoffset() for item in (winter, summer)] == [
        timedelta(hours=-5), timedelta(hours=-4)]
    # A closure off the schedule (a day of mourning) has no name.
    assert calendar.market_days(date(2025, 1, 9), date(2025, 1, 9)) == [
        MarketDay(date(2025, 1, 9), "closed", None)]
