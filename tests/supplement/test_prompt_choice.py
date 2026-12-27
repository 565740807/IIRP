"""Filled supplement prompts: chosen by filters and flipped ticks, named one batch at a time,
and requests that stay small however many items are ticked.

Uses a disposable iirp_v1_test_* database; tickers, dates and links are made up.
"""
import json
from dataclasses import replace
from datetime import date, timedelta

import pytest
from iirp.api.limits import SMALL_REQUEST_BYTES
from iirp.db import session
from iirp.models import IndexConstituentState, IndexMembership
from iirp.supplement import choice, index_dates, prompts
from sqlalchemy import select

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)
from tests.supplement.test_dividends import history

URL = "/api/v1/supplements/index_dates/prompt/filled"
DIVIDEND_URL = "/api/v1/supplements/dividends/prompt/filled"
MISSING = {"statuses": ["missing"]}
# 360 past members, each joined (from 2016) and removed a year later: 720 changes.
MEMBERS = 360


def bulk(members=MEMBERS):
    with session() as s, s.begin():
        for index in ("sp500", "nasdaq100"):
            s.add(IndexConstituentState(index_name=index, membership_from=date(2016, 1, 1)))
        for n in range(members):
            joined = date(2016, 1, 4) + timedelta(days=4 * n)
            s.add(IndexMembership(index_name=("sp500", "nasdaq100")[n % 2], ticker=f"BLK{n:03d}",
                                  joined_on=joined, removed_on=joined + timedelta(days=365),
                                  source="imported"))


def listed(client, **filters):
    return client.get("/api/v1/supplements/index_dates/gaps", params=filters).json()


def lines(text):
    return [line for line in text.splitlines() if line.startswith("index=")]


def fill(client, **body):
    response = client.post(URL, json={"language": "en", **MISSING, **body})
    assert response.status_code == 200, response.text
    return response.json()


def answer(changes):
    return json.dumps({"changes": [{
        "index": change["index_name"], "ticker": change["ticker"], "action": change["action"],
        "announced_on": str(date.fromisoformat(change["list_date"]) - timedelta(days=7)),
        "announced_session": "post", "effective_on": change["list_date"],
        "source": "Example index provider", "url": "https://example.com/a"}
        for change in changes]})


def test_every_change_is_named_over_batches_without_a_large_request(lifecycle_client):  # noqa: F811
    bulk()
    every = listed(lifecycle_client)
    assert every["summary"]["by_status"]["missing"]["changes"] == 2 * MEMBERS
    # Naming every id would be over the small request limit; the filters never are.
    ids = [change["id"] for change in every["gaps"]]
    assert len(json.dumps({"language": "en", "gaps": ids})) > SMALL_REQUEST_BYTES
    first = fill(lifecycle_client)
    assert (first["batch"], first["batches"], first["batch_size"], first["chosen"]) == (1, 15, 50, 720)
    assert len(lines(first["text"])) == first["gaps"] == 50
    named = [line for number in range(1, 16) for line in lines(fill(lifecycle_client, batch=number)["text"])]
    assert len(named) == len(set(named)) == 720
    last = fill(lifecycle_client, batch=15)
    assert (last["batch"], last["gaps"]) == (15, 20)
    # Past the last batch is the last.
    assert fill(lifecycle_client, batch=99)["batch"] == 15
    assert lines(fill(lifecycle_client, batch=99)["text"]) == lines(last["text"])


def test_the_filters_choose_what_the_ids_would(lifecycle_client):  # noqa: F811
    bulk()
    for filters in ({"index": "sp500", "year": 2017}, {"action": "remove", "year": 2019},
                    {"index": "nasdaq100", "action": "add", "year": 2016},
                    {"symbols": "blk001,BLK002,NOPE", "action": "add"}):
        shown = listed(lifecycle_client, **filters)["gaps"]
        assert 0 < len(shown) <= choice.MAX_FLIPPED
        ids = [change["id"] for change in shown]
        by_filter = fill(lifecycle_client, **filters)
        assert by_filter["chosen"] == len(shown)
        named = []
        for number in range(1, by_filter["batches"] + 1):
            batch = fill(lifecycle_client, batch=number, **filters)
            assert batch["text"] == fill(lifecycle_client, base="none", flipped=ids, batch=number,
                                         **filters)["text"], filters
            named += [line.split("ticker=")[1].split(":")[0] for line in lines(batch["text"])]
        assert named == [change["ticker"] for change in shown]
    # A flip from the rule unticks one change.
    shown = listed(lifecycle_client, index="sp500", year=2017)["gaps"]
    fewer = fill(lifecycle_client, index="sp500", year=2017, flipped=[shown[0]["id"]])
    assert fewer["chosen"] == len(shown) - 1
    assert f"ticker={shown[0]['ticker']}:" not in fewer["text"]


def test_saved_changes_leave_the_next_batch(lifecycle_client):  # noqa: F811
    bulk()
    first = fill(lifecycle_client)
    second = fill(lifecycle_client, batch=2)
    batch = listed(lifecycle_client)["gaps"][:50]
    assert [line.split("ticker=")[1].split(":")[0] for line in lines(first["text"])] == [
        change["ticker"] for change in batch]
    with session() as s, s.begin():
        assert index_dates.save(s, answer(batch), "en")["saved"] == 50
    after = fill(lifecycle_client)
    assert (after["chosen"], after["batches"]) == (670, 14)
    assert lines(after["text"]) == lines(second["text"])
    # The filled ones come back only when shown and ticked.
    assert fill(lifecycle_client, statuses=["missing", "filled"], base="all")["chosen"] == 720
    assert fill(lifecycle_client, statuses=["filled"], base="all")["chosen"] == 50
    # None ticked (the rule ticks no filled one) is an empty batch, not an error.
    nothing = fill(lifecycle_client, statuses=["filled"])
    assert (nothing["chosen"], nothing["gaps"], nothing["batches"]) == (0, 0, 1)


def test_flipped_ids_are_bounded_and_the_request_stays_small(lifecycle_client):  # noqa: F811
    bulk()
    with session() as s:
        ids = [f"{row}:remove" for row in s.scalars(select(IndexMembership.id))]
    too_many = lifecycle_client.post(URL, json={**MISSING, "flipped": ids[:choice.MAX_FLIPPED + 1]})
    assert too_many.status_code == 422
    assert too_many.json()["detail"]["code"] == "supplement.flipped_too_many"
    assert too_many.json()["detail"]["params"] == {"max": choice.MAX_FLIPPED}
    # The largest request the page can send: every flip and the longest link of codes.
    largest = {"language": "zh", "statuses": ["missing", "filled"], "base": "open",
               "flipped": ids[:choice.MAX_FLIPPED], "batch": 99999, "index": "nasdaq100",
               "action": "remove", "year": 2019, "symbols": "X" * 4000}
    assert len(json.dumps(largest).encode()) < SMALL_REQUEST_BYTES
    assert lifecycle_client.post(URL, json=largest).status_code != 413


def test_dividend_prompts_choose_and_batch_the_same_way(lifecycle_client, monkeypatch):  # noqa: F811
    for symbol in ("AAA", "BBB", "CCC", "DDD", "EEE"):
        history(symbol)
    monkeypatch.setattr(prompts, "DIVIDENDS", replace(prompts.DIVIDENDS, batch=2))
    shown = ["suspected_missing", "possible_suspension"]

    def post(**body):
        response = lifecycle_client.post(DIVIDEND_URL, json={"language": "en", "statuses": shown,
                                                             **body})
        assert response.status_code == 200, response.text
        return response.json()

    first = post()
    assert (first["batch"], first["batches"], first["chosen"], first["gaps"]) == (1, 3, 5, 2)
    assert (post(batch=3)["gaps"], post(batch=3)["missing"]) == (1, 2)
    named = [line.split(" ")[0] for number in (1, 2, 3)
             for line in post(batch=number)["text"].splitlines() if "Holdings plc" in line]
    assert named == ["AAA", "BBB", "CCC", "DDD", "EEE"]
    ids = [gap["id"] for gap in lifecycle_client.get("/api/v1/supplements/dividends/gaps").json()["gaps"]]
    assert post(base="none", flipped=ids)["text"] == first["text"]
    linked = post(symbols="ddd,eee")
    assert (linked["chosen"], linked["batches"]) == (2, 1)
    assert post(symbols="ddd,eee", base="none", flipped=ids[3:])["text"] == linked["text"]


@pytest.mark.parametrize(("items", "number", "expected"), [
    (0, 1, (1, 1, 0)), (1, 1, (1, 1, 1)), (50, 1, (1, 1, 50)), (51, 2, (2, 2, 1)),
    (100, 2, (2, 2, 50)), (101, 3, (3, 3, 1)), (101, 0, (1, 3, 50)), (101, 7, (3, 3, 1))])
def test_batch_bounds(items, number, expected):
    part = choice.batch(list(range(items)), number, 50)
    assert (part["batch"], part["batches"], len(part["items"])) == expected
    assert part["chosen"] == items


def test_an_oversized_request_names_its_kind(lifecycle_client):  # noqa: F811
    # Not a paste: the generic message, at the small limit.
    flipped = [f"{n:040d}:remove" for n in range(500)]
    response = lifecycle_client.post(URL, json={**MISSING, "flipped": flipped})
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "http.request_too_large"
    assert response.json()["limit_bytes"] == SMALL_REQUEST_BYTES
    # A pasted answer may be up to 512 KB of text; past the paste limit it may be duplicated.
    for kind in ("index_dates", "dividends"):
        for path in ("validate", "imports"):
            url = f"/api/v1/supplements/{kind}/{path}"
            fits = lifecycle_client.post(url, json={"text": " " * (64 * 1024)})
            assert fits.status_code in (200, 422), (url, fits.status_code)
            assert "events.input.empty" in fits.text
            over = lifecycle_client.post(url, json={"text": "x" * (5 * 1024**2)})
            assert over.status_code == 413
            assert over.json()["detail"]["code"] == "http.paste_too_large"
    pasted = lifecycle_client.post("/api/v1/events/sets/import", content=b"x" * (5 * 1024**2),
                                   headers={"content-type": "application/json"})
    assert pasted.json()["detail"]["code"] == "http.paste_too_large"
