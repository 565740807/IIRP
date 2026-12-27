"""The reader's order of the watched codes: kept on the server, changed only whole.

Uses a disposable iirp_v1_test_* database.
"""

import importlib.util
import threading
from datetime import timedelta
from pathlib import Path

from iirp.db import session
from iirp.models import WatchlistItem, now
from iirp.watchlist import reorder
from sqlalchemy import select, text, update

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)

ROOT = Path(__file__).resolve().parents[1]


def tickers(body):
    return [item["ticker"] for item in body["items"]]


def positions():
    with session() as s:
        return dict(s.execute(select(WatchlistItem.ticker, WatchlistItem.position)).all())


def migration():
    spec = importlib.util.spec_from_file_location(
        "migration_watchlist_position", ROOT / "migrations/versions/0021_watchlist_position.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_numbers_codes_by_when_added_then_by_code(lifecycle_client):  # noqa: F811
    at = now() - timedelta(days=3)
    with session() as s, s.begin():
        # Added at the same moment: the code decides (as the list showed them before).
        for minutes, ticker in [(0, "MSFT"), (0, "AAPL"), (5, "TSLA"), (2, "NVDA"), (5, "GOOGL")]:
            s.add(WatchlistItem(ticker=ticker, added_at=at + timedelta(minutes=minutes),
                                position=9))
    with session() as s, s.begin():
        migration().fill(s.connection())
    assert positions() == {"AAPL": 0, "MSFT": 1, "NVDA": 2, "GOOGL": 3, "TSLA": 4}
    order = ["AAPL", "MSFT", "NVDA", "GOOGL", "TSLA"]
    assert tickers(lifecycle_client.get("/api/v1/watchlist").json()) == order
    assert tickers(lifecycle_client.get("/api/v1/watchlist/board").json()) == order


def test_new_codes_join_the_end_and_a_paste_keeps_its_order(lifecycle_client):  # noqa: F811
    client = lifecycle_client
    client.post("/api/v1/watchlist/import", json={"text": "NVDA AAPL MSFT"})
    client.put("/api/v1/watchlist/order", json={"tickers": ["MSFT", "NVDA", "AAPL"]})
    client.post("/api/v1/watchlist", json={"ticker": "TSLA"})
    body = client.post("/api/v1/watchlist/import", json={"text": "META, AMZN aapl GOOGL"}).json()
    order = ["MSFT", "NVDA", "AAPL", "TSLA", "META", "AMZN", "GOOGL"]
    assert tickers(body) == order
    assert tickers(client.get("/api/v1/watchlist/board").json()) == order
    # A removed code leaves a gap; the order stays and the next code still goes last.
    client.delete("/api/v1/watchlist/NVDA")
    assert tickers(client.post("/api/v1/watchlist", json={"ticker": "NFLX"}).json()) == [
        "MSFT", "AAPL", "TSLA", "META", "AMZN", "GOOGL", "NFLX"]
    assert len(set(positions().values())) == 7


def test_an_order_must_name_every_watched_code_once(lifecycle_client):  # noqa: F811
    client = lifecycle_client
    client.post("/api/v1/watchlist/import", json={"text": "AAPL MSFT NVDA"})
    before = positions()

    def refused(order, status, code):
        answer = client.put("/api/v1/watchlist/order", json={"tickers": order})
        assert answer.status_code == status, order
        assert answer.json()["detail"]["code"] == code
        return answer.json()["detail"]["params"]

    repeated = refused(["NVDA", "AAPL", "nvda", "MSFT"], 422, "watchlist.order_repeated")
    assert repeated == {"codes": "NVDA"}
    assert refused(["NVDA", "AAPL"], 409, "watchlist.order_missing") == {"codes": "MSFT"}
    unknown = refused(["NVDA", "AAPL", "MSFT", "TSLA"], 409, "watchlist.order_unknown")
    assert unknown == {"codes": "TSLA"}
    assert refused([], 409, "watchlist.order_missing") == {"codes": "AAPL, MSFT, NVDA"}
    # Nothing was written by a refused order.
    assert positions() == before
    # Codes compare as everywhere else: brk.b is BRK-B, a leading "$" is dropped.
    client.post("/api/v1/watchlist", json={"ticker": "BRK-B"})
    body = client.put("/api/v1/watchlist/order",
                      json={"tickers": ["brk.b", "$nvda", "MSFT", "AAPL"]}).json()
    assert tickers(body) == ["BRK-B", "NVDA", "MSFT", "AAPL"]
    assert positions() == {"BRK-B": 0, "NVDA": 1, "MSFT": 2, "AAPL": 3}
    assert client.put("/api/v1/watchlist/order", json={"tickers": ["X" * 33]}).status_code == 422


def test_of_two_orders_at_once_the_later_is_kept_whole(lifecycle_client):  # noqa: F811
    lifecycle_client.post("/api/v1/watchlist/import", json={"text": "AAPL MSFT NVDA TSLA"})
    first, second = ["TSLA", "NVDA", "MSFT", "AAPL"], ["MSFT", "AAPL", "TSLA", "NVDA"]
    done = []

    def later():
        with session() as s, s.begin():
            reorder(s, second)
        done.append(True)

    with session() as s, s.begin():
        reorder(s, first)
        thread = threading.Thread(target=later)
        thread.start()
        # The second order waits for the first to finish rather than mixing with it.
        with session() as probe:
            for _ in range(200):
                waiting = probe.scalar(text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                    " AND database = (SELECT oid FROM pg_database"
                    " WHERE datname = current_database())"))
                if waiting:
                    break
                threading.Event().wait(0.02)
        assert waiting == 1 and not done
    thread.join(10)
    assert done
    saved = positions()
    assert sorted(saved.values()) == [0, 1, 2, 3]
    assert sorted(saved, key=saved.get) == second


def test_an_order_sent_during_a_removal_waits_and_is_refused_whole(lifecycle_client):  # noqa: F811
    from iirp.watchlist import remove

    lifecycle_client.post("/api/v1/watchlist/import", json={"text": "AAPL MSFT NVDA"})
    answers = []

    def order():
        answers.append(lifecycle_client.put("/api/v1/watchlist/order",
                                            json={"tickers": ["NVDA", "MSFT", "AAPL"]}))

    with session() as s, s.begin():
        remove(s, "MSFT")
        thread = threading.Thread(target=order)
        thread.start()
        # The order waits for the removal instead of meeting a row that is about to go.
        with session() as probe:
            for _ in range(200):
                waiting = probe.scalar(text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                    " AND database = (SELECT oid FROM pg_database"
                    " WHERE datname = current_database())"))
                if waiting:
                    break
                threading.Event().wait(0.02)
        assert waiting == 1 and not answers
    thread.join(10)
    assert answers[0].status_code == 409
    assert answers[0].json()["detail"]["code"] == "watchlist.order_unknown"
    assert sorted(positions()) == ["AAPL", "NVDA"]


def test_an_acknowledgement_waits_for_an_order_instead_of_meeting_it_in_a_deadlock(
        lifecycle_client):  # noqa: F811
    from iirp.watchlist import _lock, acknowledge

    lifecycle_client.post("/api/v1/watchlist/import", json={"text": "AAPL MSFT"})
    done, errors = [], []

    def acknowledged():
        try:
            with session() as s, s.begin():
                acknowledge(s, now())
            done.append(True)
        except Exception as error:  # noqa: BLE001 - reported by the assertion below
            errors.append(error)

    def position(s, ticker, value):
        s.execute(update(WatchlistItem).where(WatchlistItem.ticker == ticker)
                  .values(position=value))

    with session() as s, s.begin():
        # An order part way through: it writes the rows in the reader's order, MSFT first.
        _lock(s)
        position(s, "MSFT", 0)
        thread = threading.Thread(target=acknowledged)
        thread.start()
        # The acknowledgement waits for the list's lock before it writes any row.
        with session() as probe:
            for _ in range(200):
                waiting = list(probe.scalars(text(
                    "SELECT l.locktype FROM pg_locks l JOIN pg_stat_activity a USING (pid)"
                    " WHERE NOT l.granted AND a.datname = current_database()")))
                if waiting:
                    break
                threading.Event().wait(0.02)
        assert waiting == ["advisory"] and not done
        position(s, "AAPL", 1)
    thread.join(10)
    assert done and not errors
    assert positions() == {"MSFT": 0, "AAPL": 1}
    with session() as s:
        assert None not in set(s.scalars(select(WatchlistItem.seen_at)))
