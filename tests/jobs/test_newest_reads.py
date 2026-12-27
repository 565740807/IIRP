"""The day's filing count and the newest demands are read through their indexes on any plan.

Pages poll the freshness status every few seconds and the worker looks up the newest
long-term price update on each round. Without an index each read was a scan of the whole
``filing`` or ``batch`` table. The driver may run such a statement on a generic plan, where a
partial index applies only to a condition written as its literal, so each plan here is the
generic one. Uses a disposable iirp_v1_test_* database.
"""
from zoneinfo import ZoneInfo

from iirp.db import session
from iirp.jobs.auto_update import get_freshness
from iirp.jobs.batches import _create
from iirp.market import long_prices, refresh
from iirp.models import Filing, now

from tests.jobs.test_lifecycle import clean_lifecycle, collection, lifecycle_database  # noqa: F401
from tests.plans import generic_plans


def assert_index(plans, index, table):
    assert any(index in plan for plan in plans), plans
    for plan in plans:
        assert f"Seq Scan on {table}" not in plan, plan


def test_the_day_count_of_filings_reads_the_filing_day_index():
    day = now().astimezone(ZoneInfo("America/New_York")).date()
    with session() as s, s.begin():
        for number in range(3):
            s.add(Filing(accession=f"0000000000-26-{number:06d}", form="4", filing_date=day,
                         accepted_at=now(), status="DISCOVERED"))
    assert_index(generic_plans(get_freshness, "filing"), "ix_filing_visible_date", "filing")
    assert_index(generic_plans(get_freshness, "batch"), "ix_batch_kind_created", "batch")


def test_long_term_update_reads_use_their_partial_index():
    with session() as s, s.begin():
        _create(s, {**collection(tickers=["SYNTH"]), "long_prices": True},
                trigger="automatic", policy_key="market")
        _create(s, collection(tickers=["OTHER"]), trigger="manual")
    with session() as s:
        recent = generic_plans(lambda: refresh.seconds_per_symbol(s), "batch")
        assert_index(recent, "ix_batch_long_prices ", "batch")
        # The open update is the only entry read, not every finished one filtered on its state.
        assert_index(generic_plans(lambda: long_prices.active_batch(s), "batch"),
                     "ix_batch_long_prices_open", "batch")
        # The update status the data page polls reads no batch beyond today's updates.
        assert_index(generic_plans(lambda: refresh.all_state(s), "batch"),
                     "ix_batch_long_prices", "batch")
