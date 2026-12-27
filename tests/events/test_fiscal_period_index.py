"""The shared report ordering gives every announcement the fiscal period a full scan gives."""
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from iirp.events.dates import fiscal_period, report_index

FISCAL_ENDS = ("1231", "0926", "0131", "0630", "0628", "0331",
               None, "", "1331", "0031", "123", "abcd")


def scanned(announcement, reports, fiscal_end):
    """The period found by scanning every report for each announcement."""
    announced = announcement.get("filingDate")
    candidates = [r for r in reports if r.get("form") in {"10-Q", "10-K"} and r.get("reportDate")
                  and announced and r.get("filingDate", "") >= announced]
    if not candidates or not re.fullmatch(r"\d{4}", fiscal_end or ""):
        return None, None
    report = min(candidates, key=lambda r: (r["filingDate"], r.get("accessionNumber", "")))
    period = date.fromisoformat(report["reportDate"])
    if not 0 <= (date.fromisoformat(announced) - period).days <= 150:
        return None, None
    end_month = int(fiscal_end[:2])
    if not 1 <= end_month <= 12:
        return None, None
    end = date(period.year, end_month, 15)
    delta = (end.year - period.year) * 12 + end.month - period.month
    if delta < -1:
        end = end.replace(year=end.year + 1)
        delta += 12
    quarter = 4 - round(delta / 3)
    if report["form"] == "10-K":
        quarter = 4
    return (end.year, quarter) if 1 <= quarter <= 4 else (None, None)


def history(fiscal_month, years=range(2021, 2026)):
    """Submissions rows shaped like one issuer's: quarterly reports filed 30–80 days after the
    period (weekly calendars end near, not on, the month end), releases, amendments, other
    forms and rows repeated on an older page."""
    rows, number = [], 0

    def add(form, filed, **extra):
        nonlocal number
        number += 1
        rows.append({"accessionNumber": f"0000000001-{filed[2:4]}-{number:06d}", "form": form,
                     "filingDate": filed, "items": "2.02,9.01" if form == "8-K" else "", **extra})

    for year in years:
        for quarter in range(4):
            month = (fiscal_month + 3 * quarter) % 12 + 1
            period = date(year, month, 1) - timedelta(days=(year + quarter) % 6)
            release = period + timedelta(days=20 + (year * 7 + quarter * 11) % 40)
            report = release + timedelta(days=(year + quarter) % 3 * 3)
            add("8-K", str(release))
            add("10-K" if quarter == 3 else "10-Q", str(report), reportDate=str(period))
            add("10-Q/A", str(report + timedelta(days=60)), reportDate=str(period))
            add("424B2", str(release - timedelta(days=5)))
            add("10-Q", str(report + timedelta(days=9)))  # No report period: never a candidate.
    rows.append(dict(rows[1]))
    # Two reports on one day: the smaller accession is the one taken.
    rows.append({**rows[6], "accessionNumber": "0000000001-00-000000", "reportDate": "2019-01-31"})
    return rows


def samples():
    captured = json.loads((Path(__file__).parent / "data/earnings/captured.json").read_text())
    return [*((sample["symbol"], sample["sec_rows"]) for sample in captured),
            *((f"month {month}", history(month)) for month in (12, 9, 1, 6))]


@pytest.mark.parametrize("rows", [rows for _, rows in samples()],
                         ids=[name for name, _ in samples()])
def test_each_announcement_gets_the_scanned_period(rows):
    index = report_index(rows)
    filed = sorted({r["filingDate"] for r in rows})
    first, last = date.fromisoformat(filed[0]) - timedelta(days=3), date.fromisoformat(filed[-1])
    days = [str(first + timedelta(days=n)) for n in range((last - first).days + 3)]
    announcements = [*({"filingDate": day} for day in days), {}, {"filingDate": ""}]
    found = 0
    for announcement in announcements:
        for fiscal_end in FISCAL_ENDS:
            want = scanned(announcement, rows, fiscal_end)
            assert fiscal_period(announcement, rows, fiscal_end, index=index) == want
            assert fiscal_period(announcement, rows, fiscal_end) == want
            found += want != (None, None)
    assert found  # Each history has releases inside the 150-day window.


def test_period_window_edges_and_a_missing_period():
    report = {"accessionNumber": "1", "form": "10-Q", "filingDate": "2024-08-01",
              "reportDate": "2024-03-03"}
    for announced in ("2024-07-31", "2024-08-01"):  # 150 days, then 151 days after the period.
        assert fiscal_period({"filingDate": announced}, [report], "1231") == scanned(
            {"filingDate": announced}, [report], "1231")
    assert fiscal_period({"filingDate": "2024-07-31"}, [report], "1231") == (2024, 1)
    assert fiscal_period({"filingDate": "2024-08-01"}, [report], "1231") == (None, None)
    assert fiscal_period({"filingDate": "2024-08-02"}, [report], "1231") == (None, None)
    unreported = {**report, "reportDate": ""}
    assert fiscal_period({"filingDate": "2024-07-31"}, [unreported], "1231") == (None, None)
