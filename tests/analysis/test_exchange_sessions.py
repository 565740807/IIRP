from datetime import date

from iirp.analysis.calendar import closures, sessions


def test_sessions_are_plain_dates_without_closures():
    days = sessions(date(2024, 12, 20), date(2025, 1, 10))
    assert {type(day) for day in days} == {date}
    assert days[0] == date(2024, 12, 20) and days[-1] == date(2025, 1, 10)
    assert date(2024, 12, 25) not in days and date(2025, 1, 9) not in days


def test_closures_name_regular_holidays_within_the_range_only():
    # A day of mourning is a closure off the regular schedule, without a name.
    assert closures(date(2024, 12, 20), date(2025, 1, 10)) == {
        date(2024, 12, 25): "Christmas", date(2025, 1, 1): "New Year's Day", date(2025, 1, 9): None}
    # Holiday names are kept for whole decades; a range still sees only its own days.
    assert closures(date(2025, 1, 2), date(2025, 1, 8)) == {}
    assert closures(date(2019, 12, 20), date(2020, 1, 3)) == {
        date(2019, 12, 25): "Christmas", date(2020, 1, 1): "New Year's Day"}
