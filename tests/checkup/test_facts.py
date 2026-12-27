"""Reading a company's SEC company facts into the checkup's values (iirp.checkup.facts).

``companyfacts_samples.json``: SEC's company facts of Apple (cover-page share counts), Alphabet
(classes counted apart, so weighted average shares) and JPMorgan (a bank, no cost of revenue),
cut to the tags read and to periods ending from 2020-10.
"""

import json
from datetime import date
from pathlib import Path

import pytest
from iirp.checkup import facts

SAMPLES = json.loads((Path(__file__).parent / "companyfacts_samples.json").read_text())
APPLE, ALPHABET, JPMORGAN = "0000320193", "0001652044", "0000019617"


def item(start, end, value, filed, form="10-Q"):
    return {"start": start, "end": end, "val": value, "filed": filed, "form": form}


def doc(tag, items, taxonomy="us-gaap", unit="USD"):
    return {"facts": {taxonomy: {tag: {"units": {unit: items}}}}}


def test_apple_trailing_year_balance_sheet_and_history():
    values = facts.read(SAMPLES[APPLE])
    ttm = values["ttm"]
    assert ttm["net_income"] == {"value": 132175000000.0, "end": "2026-09-26",
                                 "filed": "2026-11-03"}
    assert ttm["cfo"]["value"] == 145097000000.0
    assert ttm["revenue"]["value"] == 478834000000.0
    assert ttm["gross_profit"]["value"] == 233602000000.0
    assert values["assets"]["value"] == 404548000000.0
    assert values["assets_prior"]["end"] == "2025-09-27"
    assert values["equity"]["value"] == 112093000000.0
    assert values["shares_source"] == "cover"
    assert values["shares"]["end"] == "2026-10-23"
    assert values["shares_prior"]["end"] == "2025-10-17"
    assert values["latest_filed"] == "2026-11-03"
    history = values["quarters"]
    assert len(history) == facts.HISTORY and history[-1]["end"] == "2026-09-26"
    # The fourth quarter is the year less nine months; the four quarters sum to the year.
    last_four = [row["net_income"] for row in history[-4:]]
    assert sum(last_four) == ttm["net_income"]["value"]
    assert history[-1]["shares"] == values["shares"]["value"]
    assert 0 < history[-1]["debt_ratio"] < 1


def test_classes_counted_apart_use_weighted_average_shares():
    values = facts.read(SAMPLES[ALPHABET])
    assert values["shares_source"] == "average"
    assert values["shares"]["end"] == "2026-09-30"
    assert values["shares_prior"]["end"] == "2025-09-30"


def test_a_bank_has_no_gross_profit():
    values = facts.read(SAMPLES[JPMORGAN])
    assert values["ttm"]["gross_profit"] is None
    assert values["ttm"]["net_income"]["end"] == "2026-09-30"


def test_sixteen_week_quarter_and_year_to_date_chain_come_first():
    # A 52/53-week year: 16, 12, 12 and 12 weeks. The fourth quarter filed directly is
    # mistagged with the year's value; the year to date chain gives the right one.
    items = [item("2025-02-02", "2025-05-24", 866, "2025-06-20"),
             item("2025-02-02", "2025-08-16", 1475, "2025-09-18"),
             item("2025-02-02", "2025-11-08", 2100, "2025-12-12"),
             item("2025-02-02", "2026-01-31", 2800, "2026-03-31", "10-K"),
             item("2025-11-09", "2026-01-31", 2800, "2026-03-31", "10-K")]
    flow = facts._flow(doc("NetIncomeLoss", items), "NetIncomeLoss")
    found = facts.quarters(flow)
    assert {end: value for end, (value, _filed) in found.items()} == {
        date(2025, 5, 24): 866, date(2025, 8, 16): 609, date(2025, 11, 8): 625,
        date(2026, 1, 31): 700}
    assert facts.trailing(flow)["value"] == 2800


def test_latest_filing_of_a_period_wins_and_other_forms_are_left_out():
    items = [item("2025-01-01", "2025-03-31", 100, "2025-05-01"),
             item("2025-01-01", "2025-03-31", 90, "2026-02-20", "10-K"),
             item("2025-04-01", "2025-06-30", 999, "2025-07-30", "8-K")]
    kept = facts._facts(doc("NetIncomeLoss", items), "us-gaap", "NetIncomeLoss", "USD")
    assert [(fact.end, fact.value, fact.filed) for fact in kept] == [
        (date(2025, 3, 31), 90, date(2026, 2, 20))]


def test_quarters_that_are_not_consecutive_give_no_trailing_year():
    items = [item("2025-01-01", "2025-03-31", 1, "2025-05-01"),
             item("2025-04-01", "2025-06-30", 1, "2025-08-01"),
             item("2025-10-01", "2025-12-31", 1, "2026-02-01"),
             item("2026-01-01", "2026-03-31", 1, "2026-05-01")]
    assert facts.trailing(facts._flow(doc("NetIncomeLoss", items), "NetIncomeLoss")) is None


def _years(tag, own, later=()):
    """2025's and 2026's values to date of one tag as {months: value}, and the comparison
    figures of 2025 (months: value) in 2026's reports."""
    ends = {3: "03-31", 6: "06-30", 9: "09-30", 12: "12-31"}
    filed = {3: "05-01", 6: "08-01", 9: "11-01"}
    items = [item(f"{year}-01-01", f"{year}-{ends[months]}", value,
                  f"{year + 1}-02-15" if months == 12 else f"{year}-{filed[months]}",
                  "10-K" if months == 12 else "10-Q")
             for year, values in own.items() for months, value in values.items()]
    items += [item("2025-01-01", f"2025-{ends[months]}", value, f"2026-{filed[months]}")
              for months, value in dict(later).items()]
    return {tag: {"units": {"USD": items}}}


def _read(*tags):
    return facts.read({"facts": {"us-gaap": {name: body for tag in tags
                                             for name, body in tag.items()}}})


def test_a_business_sold_since_does_not_swell_the_last_quarter():
    # Last year's nine months without the business sold in 2026; the year still has it.
    values = _read(_years("GrossProfit", {2025: {3: 100, 6: 200, 9: 300, 12: 400},
                                          2026: {3: 100, 6: 200, 9: 150}}, {9: 150}),
                   _years("Revenues", {2025: {3: 200, 6: 400, 9: 600, 12: 800},
                                       2026: {3: 200, 6: 400, 9: 300}}, {9: 300}))
    assert values["ttm"]["gross_profit"]["value"] == 150 + 100
    by_end = {row["end"]: row["revenue"] for row in values["quarters"]}
    assert by_end["2025-09-30"] == 200 and by_end["2025-12-31"] == 200


def test_a_year_already_on_the_new_accounting_is_compared_with_the_restated_months():
    # The annual report counts another way than the year's own nine months did.
    values = _read(_years("NetCashProvidedByUsedInOperatingActivities",
                          {2025: {9: -600, 12: 2400}, 2026: {9: 800}}, {9: 1800}))
    assert values["ttm"]["cfo"]["value"] == 800 + (2400 - 1800)


def test_the_last_quarter_an_annual_report_gives_is_the_one_used():
    # The year is on a new basis no nine months were filed on (Honeywell, 2025).
    revenue = _years("Revenues", {2025: {3: 100, 6: 200, 9: 300, 12: 370}, 2026: {9: 150}},
                     {9: 150})
    revenue["Revenues"]["units"]["USD"].append(
        item("2025-10-01", "2025-12-31", 97, "2026-02-15", "10-K"))
    values = _read(revenue)
    assert [row["revenue"] for row in values["quarters"]] == [100, 100, 100, 97]
    # The trailing year takes the difference nearest to it.
    assert values["ttm"]["revenue"]["value"] == 150 + 370 - 300


def test_a_quarter_filed_under_a_years_dates_does_not_replace_the_year():
    # A first-quarter report giving its own value for the year before (Comfort Systems, 2026).
    revenue = _years("Revenues", {2025: {3: 180, 6: 400, 9: 640, 12: 910}, 2026: {3: 280}})
    revenue["Revenues"]["units"]["USD"].append(
        item("2025-01-01", "2025-12-31", 180, "2026-05-01"))
    values = _read(revenue)
    assert values["ttm"]["revenue"]["value"] == 280 + 910 - 180
    assert [row["revenue"] for row in values["quarters"]] == [180, 220, 240, 270, 280]


@pytest.mark.parametrize("also_as_a_year", [False, True])
def test_a_year_filed_under_its_last_quarters_dates(also_as_a_year):
    # L3Harris's 2025 annual report; Oracle's 2022 one, whose year a later report gives.
    revenue = _years("Revenues", {2025: {3: 50, 6: 100, 9: 160}, 2026: {3: 60, 6: 115, 9: 175}})
    items = revenue["Revenues"]["units"]["USD"]
    items.append(item("2025-10-01", "2025-12-31", 218, "2026-02-15", "10-K"))
    if also_as_a_year:
        items.append(item("2025-01-01", "2025-12-31", 218, "2027-02-15", "10-K"))
    values = _read(revenue)
    assert values["ttm"]["revenue"]["value"] == 175 + 218 - 160
    assert [row["revenue"] for row in values["quarters"]][3] == 58


def test_a_report_missing_at_sec_does_not_hold_the_trailing_year_back():
    # No second-quarter report of 2026 among SEC's facts (Dow, United Rentals).
    values = _read(_years("NetIncomeLoss", {2025: {3: 10, 6: 20, 9: 30, 12: 40},
                                            2026: {3: 11, 9: 36}}))
    assert values["ttm"]["net_income"] == {"value": 46.0, "end": "2026-09-30",
                                           "filed": "2026-11-01"}


@pytest.mark.parametrize(("restated", "value", "end"), [
    # The same figures under another tag from 2026 (AT&T): one flow.
    (30, 33 + 40 - 30, "2026-09-30"),
    # Another figure for the same months (S&P Global, continuing operations): not one flow.
    (25, 40, "2025-12-31"),
])
def test_a_changed_tag_is_followed_when_both_give_the_same(restated, value, end):
    before, after = facts.TAGS["cfo"]
    values = _read(_years(before, {2025: {3: 10, 6: 20, 9: 30, 12: 40}}),
                   _years(after, {2026: {3: 11, 6: 22, 9: 33}}, {9: restated}))
    assert values["ttm"]["cfo"]["value"] == value and values["ttm"]["cfo"]["end"] == end


def test_a_changed_tag_keeps_its_place_before_a_wider_one():
    # The parent's income under another tag from 2026, beside income with the minority's share
    # (Freeport-McMoRan).
    parent, available, whole = facts.TAGS["net_income"]
    values = _read(_years(available, {2025: {3: 10, 6: 20, 9: 30, 12: 40}}),
                   _years(parent, {2026: {3: 11, 6: 22, 9: 33}}, {9: 30}),
                   _years(whole, {2025: {3: 15, 6: 30, 9: 45, 12: 60},
                                  2026: {3: 16, 6: 32, 9: 48}}))
    assert values["ttm"]["net_income"]["value"] == 33 + 40 - 30


def test_last_years_quarters_on_a_new_fiscal_calendar_are_not_drawn_between():
    # A year ending in May until 2026, then in December (FedEx).
    ends = ["2025-08-31", "2025-09-30", "2025-11-30", "2026-02-28", "2026-05-31", "2026-09-30"]
    kept = facts._one_calendar(map(date.fromisoformat, ends))
    assert [end.isoformat() for end in kept] == [ends[0], *ends[2:]]


def test_an_ifrs_filer_is_told_apart():
    values = facts.read(doc("ProfitLoss", [item("2025-01-01", "2025-12-31", 5, "2026-03-01",
                                                "20-F")], taxonomy="ifrs-full"))
    assert values["ifrs"] is True and values["ttm"]["net_income"] is None
    assert values["quarters"] == [] and values["latest_filed"] is None


def _cover(*counts):
    """Quarterly revenue and each quarter's cover: (quarter, count, cover date, filed)."""
    ends = [quarter for quarter, *_ in counts]
    revenue = [item(start, end, 10, filed) for start, end, filed in zip(
        ("2025-01-01", "2025-04-01", "2025-07-01"), ends, [filed for *_, filed in counts])]
    cover = [{"end": day, "val": value, "filed": filed, "form": "10-Q"}
             for _quarter, value, day, filed in counts]
    return {"facts": {"us-gaap": {"Revenues": {"units": {"USD": revenue}}},
                      "dei": {facts.COVER: {"units": {"shares": cover}}}}}


def test_a_count_says_which_days_shares_it_counts():
    values = facts.read(_cover(("2025-03-31", 100, "2025-04-20", "2025-04-25"),
                               ("2025-06-30", 400, "2025-07-20", "2025-07-25")))
    # The cover's date, not the quarter's end: a split between the two is in the count already.
    assert [row["shares_basis"] for row in values["quarters"]] == ["2025-04-20", "2025-07-20"]
    assert values["shares"]["basis"] == "2025-07-20"
    average = facts.read(SAMPLES[ALPHABET])
    # A later filing's comparative figure is in the shares of that filing.
    assert average["shares_prior"]["basis"] == average["shares_prior"]["filed"] > "2026-01-01"


def test_covers_ended_years_ago_leave_the_averages():
    """A company that once had one class keeps its old covers among its facts (Mastercard)."""
    counts = _cover(("2025-03-31", 100, "2010-04-20", "2010-04-25"))
    average = [item("2024-07-01", "2024-09-30", 90, "2025-11-01"),
               item("2025-07-01", "2025-09-30", 80, "2025-11-01")]
    counts["facts"]["us-gaap"][facts.AVERAGE] = {"units": {"shares": average}}
    values = facts.read(counts)
    assert values["shares_source"] == "average"
    assert (values["shares"]["value"], values["shares_prior"]["value"]) == (80, 90)
    # One report without a cover does not change the source.
    recent = _cover(("2025-03-31", 100, "2025-04-20", "2025-04-25"))
    recent["facts"]["us-gaap"][facts.AVERAGE] = {"units": {"shares": average}}
    assert facts.read(recent)["shares_source"] == "cover"


def test_the_minority_share_of_subsidiaries_is_no_debt():
    parent, whole = facts.TAGS["equity"]

    def equity(**values):
        tags = {tag: {"units": {"USD": [{"end": "2025-12-31", "val": value, "form": "10-K",
                                         "filed": "2026-02-15"}]}}
                for tag, value in {"Assets": 100, **values}.items()}
        return facts.read({"facts": {"us-gaap": tags}})["equity"]["value"]
    assert equity(**{parent: 40, whole: 55}) == 55
    # Agilent files other comprehensive income under the wider tag.
    assert equity(**{parent: 40, whole: -2}) == 40
    assert equity(**{parent: 40}) == 40 and equity(**{whole: 55}) == 55


DAYS = [date(2020 + index // 4, 3 * (index % 4) + 1, 20) for index in range(12)]


@pytest.mark.parametrize(("filed", "read"), [
    # A cover a thousand times too high (Packaging Corp of America, February 2026), a million.
    ([90e6, 90e6, 89.9e9, 89.8e6, 89.7e6], [90e6, 90e6, 89.9e6, 89.8e6, 89.7e6]),
    ([90e6, 90e6, 90e6, 90e6, 89.7e9], [90e6, 90e6, 90e6, 90e6, 89.7e6]),
    ([90e6, 90e12, 90e6], [90e6, 90e6, 90e6]),
    # Several too high in a short history do not make the right ones wrong.
    ([90e6, 90e9, 90e6, 90e6, 90e9, 90e6, 90e6], [90e6] * 7),
    # In thousands: one, and most of them.
    ([27.9e6, 27.9e3, 27.8e6], [27.9e6, 27.9e6, 27.8e6]),
    ([90e3, 90e3, 90e6, 90e3], [90e6] * 4),
    # A shell's before the company's own; its first own count is not too high.
    ([100, 520e6, 519e6], [520e6, 519e6]), ([1000, 1000, 1071e6], [1071e6]),
    # Splits and reverse splits are neither.
    ([28e6, 1400e6, 1390e6], [28e6, 1400e6, 1390e6]),
    ([5e9, 5e9, 1e8, 1e8, 4e6, 4e6], [5e9, 5e9, 1e8, 1e8, 4e6, 4e6]),
])
def test_counts_are_read_at_one_scale(filed, read):
    counts = [facts.Fact(None, day, value, day) for day, value in zip(DAYS, filed)]
    assert [fact.value for fact in facts._same_scale(counts)] == pytest.approx(read)


def test_the_newest_count_and_the_chart_use_the_scale_read():
    values = facts.read(_cover(("2025-03-31", 90_000_000, "2025-04-20", "2025-04-25"),
                               ("2025-06-30", 89_900, "2025-07-20", "2025-07-25"),
                               ("2025-09-30", 89_800_000, "2025-10-20", "2025-10-25")))
    assert [row["shares"] for row in values["quarters"]] == [90_000_000, 89_900_000, 89_800_000]
    assert values["shares"]["value"] == 89_800_000
