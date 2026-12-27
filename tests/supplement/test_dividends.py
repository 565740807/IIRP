"""Dividend supplements: gap list, preview, saving, the merged read and total return.

Uses a disposable iirp_v1_test_* database; amounts and links are made up.
"""
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from iirp.analysis.calendar import next_session, session_window, sessions
from iirp.db import session
from iirp.market.dividends import cash_dividends
from iirp.market.total_return import growth, total_return
from iirp.models import (
    DividendSupplement,
    LongPriceBar,
    LongPriceSeries,
    PromptTemplate,
    Security,
    SupplementImport,
    SupplementNone,
)
from iirp.supplement import dividends, gaps, kinds
from iirp.supplement.prompts import DIVIDENDS
from sqlalchemy import delete, func, select, update

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)

START, END = date(2024, 1, 2), date(2025, 12, 31)
# Quarterly payments with two missing in 2025 (May and August), resumed in November.
PAID = [next_session(day) for day in (date(2024, 2, 10), date(2024, 5, 10), date(2024, 8, 10),
                                      date(2024, 11, 10), date(2025, 2, 10), date(2025, 11, 10))]
MISSING = [next_session(date(2025, 5, 12)), next_session(date(2025, 8, 11))]


def history(symbol="SYNTH", paid=None, amount="0.5", split_days=None, close="100",
            skipped=(), statuses=None, currency="USD"):
    """A long-term series on every XNYS session of 2024-2025 with quarterly dividends."""
    paid = {day: amount for day in PAID} if paid is None else paid
    with session() as s, s.begin():
        security = Security(symbol=symbol, name=f"{symbol} Holdings plc", instrument="EQUITY",
                            currency=currency, exchange="NYQ", calendar="XNYS",
                            status="VERIFIED", metadata_json={})
        s.add(security)
        s.flush()
        series = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=START)
        s.add(series)
        s.flush()
        for day in sessions(START, END):
            if day in skipped:
                continue
            value = Decimal(close)
            s.add(LongPriceBar(cache_id=series.id, session_date=day, open=value, high=value,
                               low=value, close=value, volume=1,
                               dividends=Decimal(paid.get(day, "0")),
                               splits=Decimal((split_days or {}).get(day, "0")),
                               status=(statuses or {}).get(day, "VALID")))
        return series.id


def paste(*items, none=()):
    return json.dumps({"dividends": list(items), "none": list(none)})


def item(day, amount=0.5, ticker="SYNTH", **extra):
    return {"ticker": ticker, "ex_date": str(day), "amount": amount, "currency": "USD",
            "kind": "regular", "source": "Example newsroom", "url": "https://example.com/d",
            **extra}


def save(text, language="en"):
    with session() as s, s.begin():
        return dividends.save(s, text, language)


def check(text):
    with session() as s:
        return dividends.preview(s, text)


def series_row(s, symbol="SYNTH"):
    return s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == symbol))


def counted(start=START, end=END):
    with session() as s:
        return cash_dividends(s, series_row(s), start, end)


# --- gap list -----------------------------------------------------------------------------


def test_the_gap_rule_matches_the_diagnosis():
    payments = [(day, Decimal("0.5")) for day in PAID]
    [gap] = gaps.find_gaps(payments)
    assert (gap["after"], gap["before"], gap["missing"], gap["resumed"]) == (PAID[4], PAID[5], 2,
                                                                             True)
    cadence = gap["cadence_days"]
    intervals = sorted((PAID[k] - PAID[k - 1]).days for k in range(1, 5))
    assert cadence == (intervals[1] + intervals[2]) / 2
    assert gap["expected"] == [PAID[4] + timedelta(days=round(cadence)),
                               PAID[4] + timedelta(days=round(2 * cadence))]
    # A lower payment after the gap may be a real stop.
    lowered = payments[:-1] + [(PAID[5], Decimal("0.47"))]
    assert gaps.find_gaps(lowered)[0]["resumed"] is False
    # Fewer than three earlier intervals, or a rhythm under 25 days, is not judged.
    assert gaps.find_gaps(payments[2:]) == []
    weekly = [(START + timedelta(days=7 * k), Decimal(1)) for k in range(6)]
    assert gaps.find_gaps(weekly + [(START + timedelta(days=200), Decimal(1))]) == []
    # An interval just under 1.6 times the rhythm is not a gap.
    short = payments[:5] + [(PAID[4] + timedelta(days=int(1.6 * cadence)), Decimal("0.5"))]
    assert gaps.find_gaps(short) == []


def test_gap_list_states_follow_supplements_and_none_ranges():
    history()
    history("CUT", amount="0.5", paid={**{day: "0.5" for day in PAID[:5]}, PAID[5]: "0.2"})
    with session() as s:
        found = gaps.gap_list(s)
    assert [(g["symbol"], g["status"]) for g in found] == [("SYNTH", "suspected_missing"),
                                                          ("CUT", "possible_suspension")]
    assert gaps.summary(found)["by_status"]["suspected_missing"] == {"gaps": 1, "missing": 2,
                                                                     "symbols": 1}
    save(paste(item(MISSING[0])))
    with session() as s:
        one = gaps.gap_list(s, {"SYNTH"})[0]
    assert (one["supplemented"], one["status"]) == (1, "suspected_missing")
    save(paste(item(MISSING[1]), none=[{"ticker": "CUT", "from": "2025-03-01",
                                        "to": "2025-10-31", "source": "Example",
                                        "url": "https://example.com/n"}]))
    with session() as s:
        statuses = {g["symbol"]: g["status"] for g in gaps.gap_list(s)}
    assert statuses == {"SYNTH": "supplemented", "CUT": "confirmed_none"}


def test_gaps_are_found_again_only_for_a_series_that_changed(monkeypatch):
    history()
    history("CUT", amount="0.5", paid={**{day: "0.5" for day in PAID[:5]}, PAID[5]: "0.2"})
    history("FULL", paid={day: "0.5" for day in sorted([*PAID, *MISSING])})
    read = []
    original = gaps.saved_payments
    monkeypatch.setattr(gaps, "saved_payments",
                        lambda s, ids: read.append(sorted(ids)) or original(s, ids))

    def listed(symbols=None):
        read.clear()
        with session() as s:
            return {g["symbol"]: g["missing"] for g in gaps.gap_list(s, symbols)}, sum(read, [])

    with session() as s:
        ids = dict(s.execute(select(LongPriceSeries.symbol, LongPriceSeries.id)).all())
    assert listed() == ({"SYNTH": 2, "CUT": 2}, sorted(ids.values()))
    assert listed() == ({"SYNTH": 2, "CUT": 2}, [])  # A series without gaps is kept as well.
    # A fetch brings one missing payment: the update writes the bar and its series.
    with session() as s, s.begin():
        s.execute(update(LongPriceBar).where(LongPriceBar.cache_id == ids["SYNTH"],
                                             LongPriceBar.session_date == MISSING[0])
                  .values(dividends=Decimal("0.5")))
        s.get(LongPriceSeries, ids["SYNTH"]).attempted_at = datetime.now(timezone.utc)
    assert listed({"CUT"}) == ({"CUT": 2}, [])
    assert listed() == ({"SYNTH": 1, "CUT": 2}, [ids["SYNTH"]])
    # A write rolled back leaves what was found; a removed series is forgotten.
    with session() as s:
        s.get(LongPriceSeries, ids["CUT"]).attempted_at = datetime.now(timezone.utc)
        s.flush()
        s.rollback()
    assert listed()[1] == []
    with session() as s, s.begin():
        s.execute(delete(LongPriceBar).where(LongPriceBar.cache_id == ids["CUT"]))
        s.delete(s.get(LongPriceSeries, ids["CUT"]))
    assert listed() == ({"SYNTH": 1}, []) and ids["CUT"] not in gaps._found


def test_gaps_of_linked_codes_only(lifecycle_client):  # noqa: F811
    history()
    history("CUT", amount="0.5", paid={**{day: "0.5" for day in PAID[:5]}, PAID[5]: "0.2"})
    history("BRK-B")
    url = "/api/v1/supplements/dividends/gaps"
    everything = lifecycle_client.get(url).json()
    assert (everything["summary"]["gaps"], everything["filter"]) == (3, None)
    assert lifecycle_client.get(url, params={"symbols": ""}).json() == everything
    # Compared upper case with "." as "-", once each; unknown codes are only named.
    linked = lifecycle_client.get(url, params={"symbols": " cut,brk.b,CUT,NOPE,,"}).json()
    assert [gap["symbol"] for gap in linked["gaps"]] == ["BRK-B", "CUT"]
    assert linked["filter"] == {"symbols": ["CUT", "BRK-B", "NOPE"], "without_gaps": ["NOPE"]}
    assert linked["summary"]["symbols"] == 2
    assert linked["summary"]["by_status"]["suspected_missing"] == {"gaps": 1, "missing": 2,
                                                                   "symbols": 1}
    assert linked["summary"]["by_status"]["possible_suspension"]["gaps"] == 1
    none = lifecycle_client.get(url, params={"symbols": "NOPE"}).json()
    assert (none["gaps"], none["summary"]["gaps"]) == ([], 0)
    assert none["filter"]["without_gaps"] == ["NOPE"]


# --- preview ------------------------------------------------------------------------------


def test_preview_gives_each_status_and_counts():
    history()
    history("OTHER", currency="EUR")
    near = session_window(PAID[4], 5, 5)[-1]
    text = paste(
        item(MISSING[0]),                                    # 1 new
        item(PAID[0], amount=0.503),                         # 2 same (within 1%)
        item(PAID[1], amount=0.6),                           # 3 conflict: same day differs
        item(near),                                          # 4 conflict: Yahoo 5 sessions away
        item(near, kind="special"),                          # 5 duplicate of 4
        item(MISSING[1], ticker="NOPE"),                     # 6 no saved series
        item(date(2026, 3, 2)),                              # 7 outside the saved range
        item(date(2025, 7, 4)),                              # 8 holiday, not a session
        item(MISSING[0], ticker="OTHER"),                    # 9 quote is in EUR
        item(MISSING[1], amount=0),                          # 10 amount not positive
        {"ticker": "SYNTH", "ex_date": "2025-13-01", "amount": "x", "kind": "odd",
         "currency": "usd1", "url": "ftp://x", "extra": 1},  # 11 malformed fields
    )
    result = check(text)
    assert result["valid"] and result["counts"] == {"new": 1, "same": 1, "conflict": 2,
                                                    "rejected": 7, "none": 0}
    status = [entry["status"] for entry in result["items"]]
    assert status == ["new", "same", "conflict", "conflict", "rejected", "rejected", "rejected",
                      "rejected", "rejected", "rejected", "rejected"]
    assert result["items"][3]["yahoo_nearby"] == [{"date": PAID[4], "amount": Decimal("0.5")}]
    assert json.loads(result["items"][2]["conflict"]) == {
        "code": "supplement.conflict.same_day", "params": {"amount": "0.5"}}
    reasons = [json.loads(entry["issues"][0]["message"])["code"]
               for entry in result["items"][4:10]]
    assert reasons == ["supplement.input.duplicate", "supplement.input.not_saved",
                       "supplement.input.outside_saved", "supplement.input.not_a_session",
                       "supplement.input.currency_differs", "supplement.input.amount_not_positive"]
    fields = {issue["field"] for issue in result["items"][10]["issues"]}
    assert fields == {"extra", "ex_date", "amount", "kind", "currency", "source", "url"}
    # Nothing was written.
    with session() as s:
        assert s.scalar(select(func.count()).select_from(SupplementImport)) == 0


def test_a_special_dividend_checks_the_same_day_only():
    history()
    near = session_window(PAID[4], 5, 5)[-1]
    special = check(paste(item(near, kind="special", amount=3)))["items"][0]
    assert special["status"] == "new" and special["yahoo_nearby"]
    # One session further than the window is new for a regular dividend too.
    beyond = session_window(PAID[4], 6, 6)[-1]
    assert check(paste(item(beyond)))["items"][0]["status"] == "new"


def test_preview_warnings_do_not_block():
    history(split_days={date(2025, 9, 2): "10"})
    entry = check(paste(item(MISSING[0], amount=200, uncertain=True)))["items"][0]
    assert entry["status"] == "new" and entry["adjusted_amount"] == 20
    codes = [json.loads(warning["message"])["code"] for warning in entry["warnings"]]
    assert codes == ["events.input.uncertain", "supplement.warning.amount_unusual",
                     "supplement.warning.above_close", "supplement.warning.split_after"]
    # Saved decimals read as written: 0.5, 100 and 10, not with twelve places.
    assert [json.loads(warning["message"])["params"] for warning in entry["warnings"][1:]] == [
        {"typical": "0.5"}, {"close": "100"}, {"factor": "10"}]
    outside = check(paste(item(next_session(date(2024, 3, 20)), amount=5)))["items"][0]
    assert outside["status"] == "new" and outside["in_gap"] is False
    codes = [json.loads(warning["message"])["code"] for warning in outside["warnings"]]
    assert codes == ["supplement.warning.split_after", "supplement.warning.outside_gap"]


def test_a_malformed_document_lists_its_problems():
    history()
    broken = check('{"dividends": [ {"ticker": "SYNTH",, } ]}')
    assert broken["valid"] is False and broken["errors"][0]["index"] is None
    assert "events.input.invalid_json" in broken["errors"][0]["message"]
    empty = check('```json\n{"dividends": [], "other": 1}\n```')
    assert [error["field"] for error in empty["errors"]] == ["other", "dividends"]


# --- saving -------------------------------------------------------------------------------


def test_saving_keeps_only_new_entries_and_replaces_the_same_day():
    history()
    first = save(paste(item(MISSING[0]), item(PAID[0])))
    assert (first["saved"], first["replaced"]) == (1, 0)
    assert first["import"]["counts"]["same"] == 1
    again = save(paste(item(MISSING[0], amount=0.52, source="Second source")))
    assert (again["saved"], again["replaced"]) == (1, 1)
    with session() as s:
        [row] = s.scalars(select(DividendSupplement)).all()
        assert (row.amount, row.source, row.import_id) == (Decimal("0.52"), "Second source",
                                                           again["import"]["id"])
        assert s.scalar(select(func.count()).select_from(SupplementImport)) == 2
    try:
        save(paste(item(PAID[0])))
    except ValueError as exc:
        assert "supplement.nothing_to_save" in str(exc)
    else:
        raise AssertionError("nothing to save")


def test_disable_delete_and_whole_import_delete(lifecycle_client):  # noqa: F811
    history()
    saved = save(paste(item(MISSING[0]), item(MISSING[1]),
                       none=[{"ticker": "SYNTH", "from": "2025-03-01", "to": "2025-04-01",
                              "source": "Example", "url": "https://example.com/n"}]))
    rows = lifecycle_client.get("/api/v1/supplements/dividends/rows").json()
    assert rows["used"] and rows["counts"] == {"used": 2}
    first, second = (row["id"] for row in rows["rows"])
    off = lifecycle_client.patch(f"/api/v1/supplements/dividends/rows/{first}",
                                 json={"enabled": False})
    assert off.json() == {"id": first, "enabled": False, "deleted": False}
    assert list(counted()) == [*PAID[:5], MISSING[1], PAID[5]]
    assert lifecycle_client.delete(f"/api/v1/supplements/dividends/rows/{second}").json()[
        "deleted"]
    assert lifecycle_client.get("/api/v1/supplements/dividends/rows").json()["counts"] == {
        "disabled": 1}
    listed = lifecycle_client.get("/api/v1/supplements/dividends/imports").json()
    assert listed[0]["rows"] == {"dividend_supplement": 1, "supplement_none": 1}
    gone = lifecycle_client.delete(f"/api/v1/supplements/dividends/imports/{saved['import']['id']}")
    assert gone.status_code == 200 and gone.json()["rows"]["dividend_supplement"] == 1
    with session() as s:
        for table in (SupplementImport, DividendSupplement, SupplementNone):
            assert s.scalar(select(func.count()).select_from(table)) == 0
    missing = lifecycle_client.delete(f"/api/v1/supplements/dividends/rows/{first}")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "supplement.row_not_found"


# --- merged read and total return -------------------------------------------------------


def test_supplement_fills_only_where_yahoo_has_nothing_nearby():
    history()
    near = session_window(PAID[4], 5, 5)[-1]
    with session() as s, s.begin():
        record = SupplementImport(kind="dividends", language="en", text="{}", counts={})
        s.add(record)
        s.flush()
        for day in (MISSING[0], near, PAID[0]):
            s.add(DividendSupplement(import_id=record.id, symbol="SYNTH", ex_date=day,
                                     amount=Decimal("0.5"), currency="USD", kind="special",
                                     source="Example", url="https://example.com/d"))
    found = counted()
    assert found[MISSING[0]]["source"] == "supplement" and found[PAID[0]]["source"] == "yahoo"
    assert near not in found and len(found) == len(PAID) + 1


def test_a_later_yahoo_answer_takes_over():
    series_id = history()
    save(paste(item(MISSING[0])))
    assert counted()[MISSING[0]]["source"] == "supplement"
    # Yahoo brings the payment back two sessions later than the pasted date.
    later = session_window(MISSING[0], 0, 2)[-1]
    with session() as s, s.begin():
        s.execute(update(LongPriceBar).where(LongPriceBar.cache_id == series_id,
                                             LongPriceBar.session_date == later)
                  .values(dividends=Decimal("0.5")))
    found = counted()
    assert MISSING[0] not in found and found[later]["source"] == "yahoo"
    with session() as s:
        assert dividends.saved_rows(s)["rows"][0]["state"] == "covered_by_yahoo"


def test_split_after_the_ex_date_divides_the_amount():
    split_day = next_session(date(2025, 9, 2))
    history(split_days={split_day: "4", MISSING[1]: "2"})
    save(paste(item(MISSING[0], amount=2), item(MISSING[1], amount=2)))
    found = counted()
    # Both splits come after the first; the second's own-day split is not counted.
    assert found[MISSING[0]]["amount"] == Decimal("0.25")
    assert found[MISSING[1]]["amount"] == Decimal("0.5")


def test_an_ex_date_off_the_saved_valid_bars_is_not_counted():
    history(statuses={MISSING[0]: "NEEDS_REVIEW"})
    with session() as s, s.begin():
        record = SupplementImport(kind="dividends", language="en", text="{}", counts={})
        s.add(record)
        s.flush()
        for day in (MISSING[0], date(2025, 7, 5)):
            s.add(DividendSupplement(import_id=record.id, symbol="SYNTH", ex_date=day,
                                     amount=Decimal("0.5"), currency="USD", kind="regular",
                                     source="Example", url="https://example.com/d"))
    assert MISSING[0] not in counted() and date(2025, 7, 5) not in counted()
    with session() as s:
        states = {row["ex_date"]: row["state"] for row in dividends.saved_rows(s)["rows"]}
    assert set(states.values()) == {"not_a_session"}


def test_total_return_counts_supplements_and_matches_yahoo_when_off(lifecycle_client):  # noqa: F811
    history()
    with session() as s:
        before = total_return(s, "SYNTH", START, END)
    save(paste(item(MISSING[0]), item(MISSING[1])))
    with session() as s:
        filled = total_return(s, "SYNTH", START, END)
        rows = growth(s, ["SYNTH"], START, END)["SYNTH"]
    assert filled["dividends"] == before["dividends"] + 1
    assert [entry["date"] for entry in filled["supplemented"]] == MISSING
    assert filled["supplemented"][0]["url"] == "https://example.com/d"
    assert before["supplemented"] == [] and filled["total_return"] > before["total_return"]
    sources = {row["date"]: row["dividend_source"] for row in rows if row["dividend_source"]}
    assert sources == {**dict.fromkeys(PAID, "yahoo"), **dict.fromkeys(MISSING, "supplement")}
    # Growth only changes from the supplemented ex-dates on.
    with session() as s:
        plain = {row["date"]: row["total"] for row in growth(s, ["SYNTH"], START, END)["SYNTH"]}
    assert lifecycle_client.put("/api/v1/supplements/dividends/setting",
                                json={"used": False}).json() == {"kind": "dividends",
                                                                 "used": False}
    with session() as s:
        assert total_return(s, "SYNTH", START, END) == before
        off = {row["date"]: row["total"] for row in growth(s, ["SYNTH"], START, END)["SYNTH"]}
    changed = sorted(day for day in plain if plain[day] != off[day])
    assert changed[0] == MISSING[0]
    assert lifecycle_client.get("/api/v1/supplements/dividends/setting").json()["used"] is False


# --- prompts ------------------------------------------------------------------------------


def test_prompt_template_save_restore_and_newer_default(lifecycle_client):  # noqa: F811
    base = "/api/v1/supplements/dividends/prompt"
    default = lifecycle_client.get(base, params={"language": "en"}).json()
    assert default["is_default"] and "{{gaps}}" in default["text"]
    saved = lifecycle_client.put(base, params={"language": "en"},
                                 json={"text": "Mine: {{gaps}}"}).json()
    assert saved["text"] == "Mine: {{gaps}}" and not saved["is_default"]
    assert not saved["default_changed"]
    with session() as s, s.begin():
        s.get(PromptTemplate, ("dividends", "en")).updated_at = datetime(2026, 1, 1,
                                                                         tzinfo=timezone.utc)
    assert lifecycle_client.get(base, params={"language": "en"}).json()["default_changed"]
    assert lifecycle_client.get(base, params={"language": "zh"}).json()["is_default"]
    restored = lifecycle_client.delete(base, params={"language": "en"}).json()
    assert restored["is_default"] and restored["text"] == DIVIDENDS.defaults["en"]
    assert lifecycle_client.get(base, params={"language": "en"}).json()["is_default"]
    empty = lifecycle_client.put(base, json={"text": "   "})
    assert empty.status_code == 422
    unknown = lifecycle_client.get("/api/v1/supplements/unknown/prompt")
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "supplement.kind_unknown"


def test_the_filled_prompt_names_each_chosen_gap(lifecycle_client):  # noqa: F811
    history()
    listed = lifecycle_client.get("/api/v1/supplements/dividends/gaps").json()
    assert listed["summary"]["missing"] == 2
    [gap] = listed["gaps"]
    url = "/api/v1/supplements/dividends/prompt/filled"
    shown = ["suspected_missing", "possible_suspension"]
    filled = lifecycle_client.post(url, json={"language": "en", "statuses": shown}).json()
    assert f"SYNTH (SYNTH Holdings plc): after {PAID[4]} and before {PAID[5]}" in filled["text"]
    assert "about 2 missing" in filled["text"] and "{{gaps}}" not in filled["text"]
    zh = lifecycle_client.post(url, json={"language": "zh", "statuses": shown, "base": "none",
                                          "flipped": [gap["id"]]}).json()
    assert "预计缺 2 次" in zh["text"] and filled["missing"] == 2
    assert (filled["gaps"], filled["symbols"]) == (1, 1)
    assert (filled["batch"], filled["batches"], filled["chosen"]) == (1, 1, 1)
    stale = lifecycle_client.post(url, json={"statuses": shown, "flipped": ["SYNTH:2020-01-02"]})
    assert stale.status_code == 422
    assert stale.json()["detail"]["code"] == "supplement.gap_unknown"


def test_validate_and_save_over_http(lifecycle_client):  # noqa: F811
    history()
    text = paste(item(MISSING[0]), item("2025-13-40"))
    preview = lifecycle_client.post("/api/v1/supplements/dividends/validate",
                                    json={"text": text}).json()
    assert preview["counts"]["new"] == 1 and preview["counts"]["rejected"] == 1
    assert preview["items"][1]["issues"][0]["field"] == "ex_date"
    created = lifecycle_client.post("/api/v1/supplements/dividends/imports",
                                    json={"text": text, "language": "zh"})
    assert created.status_code == 201 and created.json()["saved"] == 1
    assert created.json()["import"]["language"] == "zh"
    broken = lifecycle_client.post("/api/v1/supplements/dividends/imports", json={"text": "{"})
    assert broken.status_code == 422


def test_kinds_are_registered_and_used_by_default():
    assert set(kinds.kinds()) >= {"dividends"}
    with session() as s:
        assert kinds.used(s, "dividends")
