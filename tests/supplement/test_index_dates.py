"""Index change announcement dates: change list, matching, preview, saving and the reader.

Uses a disposable iirp_v1_test_* database; tickers, dates and links are made up.
"""
import json
from datetime import date, datetime, timezone

from iirp.db import session
from iirp.market.membership import announcement
from iirp.models import (
    IndexAnnouncement,
    IndexConstituentState,
    IndexMembership,
    PromptTemplate,
    Security,
    SupplementImport,
)
from iirp.supplement import index_dates, kinds
from iirp.supplement.prompts import INDEX_DATES
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)

KNOWN_FROM = date(2016, 1, 1)
# The first weekly list was saved on 2026-10-01: dates from then on are observed.
INTERVALS = {
    # Joined before the membership is known: only its removal (from the dataset) counts.
    "OLD": ("sp500", "imported", date(2010, 1, 4), date(2019, 3, 18), None),
    "NEWA": ("sp500", "imported", date(2018, 6, 18), None, None),
    # Not in the dataset: dated on the first saved list, as an observed addition.
    "SEED": ("sp500", "observed", date(2026, 10, 1), None, None),
    "NEWB": ("sp500", "observed", date(2026, 10, 23), None, None),
    # Imported, then dropped by a saved list: its removal is observed.
    "GONE": ("sp500", "imported", date(2017, 1, 3), date(2026, 10, 23), None),
    # A ticker change in the weekly lists: closed and opened on one day with one CIK.
    "OLDT": ("sp500", "imported", date(2015, 5, 1), date(2026, 10, 16), "0000000042"),
    "NEWT": ("sp500", "observed", date(2026, 10, 16), None, "0000000042"),
    "NQA": ("nasdaq100", "imported", date(2024, 12, 23), None, None),
}


def membership():
    with session() as s, s.begin():
        for index in ("sp500", "nasdaq100"):
            s.add(IndexConstituentState(index_name=index, membership_from=KNOWN_FROM))
        s.add(Security(symbol="NEWB", name="NEWB Holdings Inc", instrument="EQUITY",
                       currency="USD", exchange="NYQ", calendar="XNYS", status="VERIFIED",
                       metadata_json={}))
        ids = {}
        for ticker, (index, source, joined, removed, cik) in INTERVALS.items():
            row = IndexMembership(index_name=index, ticker=ticker, cik=cik, joined_on=joined,
                                  removed_on=removed, source=source)
            s.add(row)
            s.flush()
            ids[ticker] = row.id
        return ids


def paste(*items):
    return json.dumps({"changes": list(items)})


def item(ticker, action, effective, announced, index="sp500", **extra):
    return {"index": index, "ticker": ticker, "action": action, "announced_on": str(announced),
            "announced_session": "post", "effective_on": str(effective),
            "source": "Example index provider", "url": "https://example.com/i", **extra}


def check(text):
    with session() as s:
        return index_dates.preview(s, text)


def save(text, language="en"):
    with session() as s, s.begin():
        return index_dates.save(s, text, language)


def listed(**filters):
    with session() as s:
        return index_dates.report(s, **filters)


# --- change list --------------------------------------------------------------------------


def test_the_change_list_has_each_addition_and_removal():
    ids = membership()
    found = listed()
    changes = {(c["ticker"], c["action"]): (c["list_date"], c["list_date_kind"]) for c in found["gaps"]}
    assert changes == {
        ("OLD", "remove"): (date(2019, 3, 18), "effective"),
        ("NEWA", "add"): (date(2018, 6, 18), "effective"),
        ("SEED", "add"): (date(2026, 10, 1), "observed"),
        ("NEWB", "add"): (date(2026, 10, 23), "observed"),
        ("GONE", "add"): (date(2017, 1, 3), "effective"),
        ("GONE", "remove"): (date(2026, 10, 23), "observed"),
        ("NQA", "add"): (date(2024, 12, 23), "effective"),
    }
    assert found["summary"] == {"changes": 7, "symbols": 6, "by_status": {
        "missing": {"changes": 7, "symbols": 6}, "filled": {"changes": 0, "symbols": 0}}}
    assert found["years"] == [2026, 2024, 2019, 2018, 2017]
    newb = next(c for c in found["gaps"] if c["ticker"] == "NEWB")
    assert newb["id"] == f"{ids['NEWB']}:add" and newb["name"] == "NEWB Holdings Inc"
    # Newest first within a status.
    assert [c["list_date"] for c in found["gaps"]] == sorted((c["list_date"] for c in found["gaps"]),
                                                       reverse=True)

    assert {c["ticker"] for c in listed(index="nasdaq100")["gaps"]} == {"NQA"}
    removals = listed(action="remove")
    assert {c["ticker"] for c in removals["gaps"]} == {"OLD", "GONE"}
    assert removals["summary"]["changes"] == 2 and removals["years"] == found["years"]
    assert {c["ticker"] for c in listed(year=2026)["gaps"]} == {"SEED", "NEWB", "GONE"}
    linked = listed(symbols=[" gone", "NOPE", "GONE"])
    assert {c["ticker"] for c in linked["gaps"]} == {"GONE"}
    assert linked["filter"] == {"symbols": ["GONE", "NOPE"], "without_gaps": ["NOPE"]}
    assert linked["summary"]["changes"] == 2


def test_a_saved_announcement_fills_its_change(lifecycle_client):  # noqa: F811
    membership()
    save(paste(item("NEWA", "add", date(2018, 6, 18), date(2018, 6, 8))))
    url = "/api/v1/supplements/index_dates/gaps"
    found = lifecycle_client.get(url).json()
    assert found["summary"]["by_status"]["filled"] == {"changes": 1, "symbols": 1}
    assert found["summary"]["by_status"]["missing"]["changes"] == 6
    # Missing changes come first; the filled one carries its saved day.
    assert found["gaps"][-1]["ticker"] == "NEWA" and found["gaps"][-1]["status"] == "filled"
    assert found["gaps"][-1]["announced_on"] == "2018-06-08"
    assert lifecycle_client.get(url, params={"symbols": ""}).json() == found
    narrowed = lifecycle_client.get(url, params={"index": "sp500", "action": "add",
                                                 "year": 2018}).json()
    assert [c["ticker"] for c in narrowed["gaps"]] == ["NEWA"]
    assert lifecycle_client.get(url, params={"index": "dow"}).status_code == 422


# --- matching and preview -----------------------------------------------------------------


def test_preview_gives_each_status_and_counts():
    membership()
    save(paste(item("NEWA", "add", date(2018, 6, 18), date(2018, 6, 8)),
               item("OLD", "remove", date(2019, 3, 18), date(2019, 3, 1))))
    checked = check(paste(
        item("NEWB", "add", date(2026, 10, 19), date(2026, 10, 9)),
        item("NEWA", "add", date(2018, 6, 18), date(2018, 6, 8)),
        item("OLD", "remove", date(2019, 3, 18), date(2019, 3, 8)),
        item("NEWB", "remove", date(2026, 10, 19), date(2026, 10, 9)),
        item("NEWB", "add", date(2026, 10, 20), date(2026, 10, 9)),
        item("GONE", "remove", date(2026, 10, 19), date(2026, 10, 20)),
        item("NQA", "add", date(2024, 12, 23), date(2024, 12, 13), index="dow"),
        item("OLDT", "remove", date(2026, 10, 16), date(2026, 10, 6)),
    ))
    assert checked["valid"]
    assert [entry["status"] for entry in checked["items"]] == [
        "new", "same", "conflict", "rejected", "rejected", "rejected", "rejected", "rejected"]
    assert checked["counts"] == {"new": 1, "same": 1, "conflict": 1, "rejected": 5}
    new, same, conflict, other_action, twice, late, bad_index, renamed = checked["items"]
    assert (new["list_date"], new["list_date_kind"]) == (date(2026, 10, 23), "observed")
    assert new["warnings"] == []
    assert same["saved_announced_on"] == date(2018, 6, 8)
    assert conflict["saved_announced_on"] == date(2019, 3, 1) and conflict["replaces"]
    assert json.loads(conflict["conflict"])["code"] == "supplement.index.conflict"
    assert json.loads(other_action["issues"][0]["message"])["code"] == "supplement.index.no_change"
    assert json.loads(twice["issues"][0]["message"])["params"]["other"] == 1
    assert json.loads(late["issues"][0]["message"])["code"] == "supplement.index.after_effective"
    assert bad_index["issues"][0]["field"] == "index"
    # A ticker change is not an index change: nothing to match.
    assert renamed["issues"][0]["field"] == "effective_on"
    with session() as s:
        assert s.scalar(select(func.count()).select_from(IndexAnnouncement)) == 2


def test_an_effective_list_date_matches_within_ten_days():
    membership()
    days = {day: check(paste(item("NQA", "add", date(2024, 12, day), date(2024, 12, 1),
                                  index="nasdaq100")))["items"][0]["status"]
            for day in (12, 13, 31)}
    assert days == {12: "rejected", 13: "new", 31: "new"}
    late = check(paste(item("NQA", "add", date(2025, 1, 3), date(2024, 12, 1),
                            index="nasdaq100")))["items"][0]
    assert late["status"] == "rejected"
    message = json.loads(late["issues"][0]["message"])
    assert message["code"] == "supplement.index.no_change_dates"
    assert message["params"]["dates"] == ["2024-12-23"]


def test_an_observed_list_date_may_trail_a_week_more():
    membership()
    # NEWB was seen on 2026-10-23: the effective day may be up to 17 days before it.
    statuses = {day: check(paste(item("NEWB", "add", day, date(2026, 9, 1))))["items"][0]["status"]
                for day in (date(2026, 10, 5), date(2026, 10, 6), date(2026, 11, 2),
                            date(2026, 11, 3))}
    assert statuses == {date(2026, 10, 5): "rejected", date(2026, 10, 6): "new",
                        date(2026, 11, 2): "new", date(2026, 11, 3): "rejected"}


def codes(entry):
    return [json.loads(warning["message"])["code"] for warning in entry["warnings"]]


def test_preview_warnings_do_not_block():
    membership()
    # 2024-12-23 to 12-27 is three sessions (24, 26, 27); to 12-30, four.
    near, far = check(paste(
        item("NQA", "add", date(2024, 12, 27), date(2024, 11, 27), index="nasdaq100"),
        item("NQA", "add", date(2024, 12, 30), date(2024, 11, 26), index="nasdaq100",
             uncertain=True, note="SYNTHETIC")))["items"]
    assert (near["status"], codes(near)) == ("new", [])
    assert far["status"] == "rejected"  # the same change twice
    alone = check(paste(item("NQA", "add", date(2024, 12, 30), date(2024, 11, 26),
                             index="nasdaq100", uncertain=True)))["items"][0]
    assert alone["status"] == "new"
    assert codes(alone) == ["events.input.uncertain", "supplement.index.early",
                            "supplement.index.effective_far"]
    assert json.loads(alone["warnings"][1]["message"])["params"]["days"] == 34
    # An observed list date counts from the week before it: 10-13 is three sessions from
    # 10-16, 10-12 (a Monday) four.
    for day, expected in ((date(2026, 10, 13), []), (date(2026, 10, 12),
                                                     ["supplement.index.effective_far"])):
        entry = check(paste(item("NEWB", "add", day, date(2026, 10, 2))))["items"][0]
        assert (entry["status"], codes(entry)) == ("new", expected)


def test_a_malformed_document_lists_its_problems():
    for text in ("", "not json", json.dumps({"changes": []}), json.dumps({"rows": [{}]})):
        assert not check(text)["valid"]
    unknown = check(json.dumps({"changes": [item("NEWB", "add", "2026-10-19", "2026-10-09")],
                                "extra": 1}))
    assert unknown["errors"][0]["field"] == "extra"
    entry = check(json.dumps([{"index": "sp500", "ticker": "new b!", "action": "join",
                               "announced_on": "2026/10/09", "announced_session": "evening",
                               "effective_on": "2026-02-30", "url": "ftp://x",
                               "uncertain": "yes", "color": 1}]))["items"][0]
    assert entry["status"] == "rejected"
    assert sorted(issue["field"] for issue in entry["issues"]) == sorted([
        "color", "ticker", "source", "url", "action", "announced_session", "announced_on",
        "effective_on", "uncertain"])


# --- saving, rows, imports and the switch -------------------------------------------------


def test_saving_replaces_a_conflict_and_keeps_one_row_per_change():
    membership()
    first = save(paste(item("NEWB", "add", date(2026, 10, 19), date(2026, 10, 9))))
    assert (first["saved"], first["replaced"]) == (1, 0)
    again = check(paste(item("NEWB", "add", date(2026, 10, 19), date(2026, 10, 9))))
    assert again["counts"]["same"] == 1
    try:
        save(paste(item("NEWB", "add", date(2026, 10, 19), date(2026, 10, 9))))
    except ValueError as exc:
        assert json.loads(str(exc))["code"] == "supplement.index.nothing_to_save"
    else:
        raise AssertionError("nothing new was saved")
    second = save(paste(item("NEWB", "add", date(2026, 10, 19), date(2026, 10, 12),
                             announced_session="pre", note="SYNTHETIC correction")))
    assert (second["saved"], second["replaced"]) == (1, 1)
    with session() as s:
        [row] = s.scalars(select(IndexAnnouncement)).all()
        assert (row.announced_on, row.announced_session, row.note) == (
            date(2026, 10, 12), "pre", "SYNTHETIC correction")
        assert row.import_id == second["import"]["id"] and row.ticker == "NEWB"


def test_disable_delete_and_whole_import_delete(lifecycle_client):  # noqa: F811
    membership()
    saved = save(paste(item("NEWB", "add", date(2026, 10, 19), date(2026, 10, 9)),
                       item("GONE", "remove", date(2026, 10, 19), date(2026, 10, 9)),
                       item("NQA", "add", date(2024, 12, 23), date(2024, 12, 13),
                            index="nasdaq100")))
    base = "/api/v1/supplements/index_dates"
    rows = lifecycle_client.get(f"{base}/rows").json()
    assert rows["used"] and rows["counts"] == {"used": 3}
    first, second = rows["rows"][0]["id"], rows["rows"][1]["id"]
    assert rows["rows"][0]["list_date"] == "2026-10-23"
    off = lifecycle_client.patch(f"{base}/rows/{first}", json={"enabled": False}).json()
    assert off == {"id": first, "enabled": False, "deleted": False}
    assert lifecycle_client.delete(f"{base}/rows/{second}").json()["deleted"]
    assert lifecycle_client.get(f"{base}/rows").json()["counts"] == {"disabled": 1, "used": 1}
    # A disabled row still fills its change; a deleted one no longer does.
    assert lifecycle_client.get(f"{base}/gaps").json()["summary"]["by_status"]["filled"][
        "changes"] == 2
    listed_imports = lifecycle_client.get(f"{base}/imports").json()
    assert listed_imports[0]["rows"] == {"index_announcement": 2}
    assert listed_imports[0]["counts"] == {"new": 3, "same": 0, "conflict": 0, "rejected": 0}
    assert lifecycle_client.get("/api/v1/supplements/dividends/imports").json() == []
    other_kind = lifecycle_client.delete(
        f"/api/v1/supplements/dividends/imports/{saved['import']['id']}")
    assert other_kind.status_code == 404
    gone = lifecycle_client.delete(f"{base}/imports/{saved['import']['id']}")
    assert gone.status_code == 200
    assert lifecycle_client.get(f"{base}/rows").json()["rows"] == []
    with session() as s:
        assert s.scalar(select(func.count()).select_from(SupplementImport)) == 0
    assert lifecycle_client.delete(f"{base}/rows/{first}").status_code == 404


def test_http_validate_and_save(lifecycle_client):  # noqa: F811
    membership()
    base = "/api/v1/supplements/index_dates"
    text = paste(item("NEWB", "add", date(2026, 10, 19), date(2026, 10, 9), uncertain=True))
    checked = lifecycle_client.post(f"{base}/validate", json={"text": text}).json()
    assert checked["counts"] == {"new": 1, "same": 0, "conflict": 0, "rejected": 0}
    assert checked["items"][0]["list_date_kind"] == "observed"
    assert checked["items"][0]["index_name"] == "sp500" and checked["items"][0]["uncertain"]
    stored = lifecycle_client.post(f"{base}/imports", json={"text": text, "language": "zh"})
    assert stored.status_code == 201 and stored.json()["saved"] == 1
    assert stored.json()["import"]["kind"] == "index_dates"
    nothing = lifecycle_client.post(f"{base}/imports", json={"text": text})
    assert nothing.status_code == 422


def test_the_reader_follows_the_switch_the_row_and_the_change(lifecycle_client):  # noqa: F811
    ids = membership()
    save(paste(item("GONE", "remove", date(2026, 10, 19), date(2026, 10, 9)),
               item("NEWB", "add", date(2026, 10, 19), date(2026, 10, 9),
                    announced_session="unknown")))

    def read(ticker, action):
        with session() as s:
            return announcement(s, ids[ticker], action)

    found = read("GONE", "remove")
    assert {key: found[key] for key in ("announced_on", "session", "effective_on")} == {
        "announced_on": date(2026, 10, 9), "session": "post", "effective_on": date(2026, 10, 19)}
    assert read("GONE", "add") is None and read("NEWA", "add") is None
    assert lifecycle_client.put("/api/v1/supplements/index_dates/setting",
                                json={"used": False}).json() == {"kind": "index_dates",
                                                                 "used": False}
    assert read("GONE", "remove") is None
    with session() as s:
        assert not kinds.used(s, "index_dates") and kinds.used(s, "dividends")
    lifecycle_client.put("/api/v1/supplements/index_dates/setting", json={"used": True})
    assert read("GONE", "remove")["id"] == found["id"]
    with session() as s, s.begin():
        s.get(IndexAnnouncement, found["id"]).enabled = False
    assert read("GONE", "remove") is None
    # A change the interval no longer has: an addition dated from the start of the
    # known membership, a removal listed again.
    assert read("NEWB", "add")["session"] == "unknown"
    with session() as s, s.begin():
        s.get(IndexMembership, ids["NEWB"]).joined_on = KNOWN_FROM
    assert read("NEWB", "add") is None
    with session() as s, s.begin():
        s.get(IndexAnnouncement, found["id"]).enabled = True
        s.get(IndexMembership, ids["GONE"]).removed_on = None
    assert read("GONE", "remove") is None
    rows = lifecycle_client.get("/api/v1/supplements/index_dates/rows").json()
    assert rows["counts"] == {"no_change": 2}
    # Deleting an interval deletes its announcements.
    with session() as s, s.begin():
        s.delete(s.get(IndexMembership, ids["GONE"]))
    with session() as s:
        assert s.scalar(select(func.count()).select_from(IndexAnnouncement)) == 1


# --- prompt ---------------------------------------------------------------------------------


def test_prompt_template_save_and_restore(lifecycle_client):  # noqa: F811
    base = "/api/v1/supplements/index_dates/prompt"
    default = lifecycle_client.get(base, params={"language": "zh"}).json()
    assert default["is_default"] and "{{gaps}}" in default["text"]
    assert default["text"] == INDEX_DATES.defaults["zh"]
    saved = lifecycle_client.put(base, params={"language": "zh"},
                                 json={"text": "Mine: {{gaps}}"}).json()
    assert saved["text"] == "Mine: {{gaps}}" and not saved["is_default"]
    with session() as s, s.begin():
        s.get(PromptTemplate, ("index_dates", "zh")).updated_at = datetime(
            2026, 1, 1, tzinfo=timezone.utc)
    assert lifecycle_client.get(base, params={"language": "zh"}).json()["default_changed"]
    # The dividends template is its own.
    assert lifecycle_client.get("/api/v1/supplements/dividends/prompt",
                                params={"language": "zh"}).json()["is_default"]
    assert lifecycle_client.delete(base, params={"language": "zh"}).json()["is_default"]
    assert lifecycle_client.get(base, params={"language": "zh"}).json()["is_default"]


def test_the_filled_prompt_names_each_chosen_change(lifecycle_client):  # noqa: F811
    ids = membership()
    chosen = [f"{ids['NEWB']}:add", f"{ids['OLD']}:remove", f"{ids['NEWB']}:add"]
    url = "/api/v1/supplements/index_dates/prompt/filled"
    picked = {"statuses": ["missing"], "base": "none"}
    filled = lifecycle_client.post(url, json={"language": "en", **picked,
                                              "flipped": chosen}).json()
    assert ("index=sp500 (S&P 500), action=add, ticker=NEWB (NEWB Holdings Inc): list date "
            "2026-10-23 (day a new list showed it") in filled["text"]
    assert ("index=sp500 (S&P 500), action=remove, ticker=OLD: list date 2019-03-18 "
            "(effective date)") in filled["text"]
    assert (filled["gaps"], filled["symbols"], filled["placeholder_missing"]) == (2, 2, False)
    zh = lifecycle_client.post(url, json={"language": "zh", **picked,
                                          "flipped": chosen[:1]}).json()
    assert ("index=sp500（标普 500）、action=add（调入）、ticker=NEWB（NEWB Holdings Inc）："
            "名单里的日期 2026-10-23") in zh["text"]
    stale = lifecycle_client.post(url, json={**picked, "flipped": ["nope:add"]})
    assert stale.status_code == 422
    assert stale.json()["detail"]["code"] == "supplement.gap_unknown"
